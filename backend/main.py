from flask import Flask, jsonify, request, Response, redirect, session, g, make_response, render_template_string
from functools import wraps
import httpx, os, io, zipfile, time, json, struct, requests, secrets
import lz4.block, re
from urllib.parse import urlparse, urljoin, urlencode
import hashlib
import hmac
from supabase import create_client, Client
from datetime import datetime, timedelta, timezone


def extract_asset_id(raw_id: str) -> int:
    """Extract numeric asset ID from various Roblox URL formats.
    Accepts: rbxassetid://N, N (digits), roblox.com/asset/?id=N, assetdelivery.roblox.com/v1/asset/?id=N
    Returns int ID or raises ValueError.
    Never fetches caller-supplied URLs.
    """
    if not raw_id:
        raise ValueError("empty id")
    # Strict regex: only extract numeric ID from known patterns
    # rbxassetid://123456
    m = re.match(r'^rbxassetid://(\d+)$', raw_id.strip())
    if m:
        return int(m.group(1))
    # Bare digits
    m = re.match(r'^(\d+)$', raw_id.strip())
    if m:
        return int(m.group(1))
    # roblox.com/asset/?id=123456 (and variations)
    m = re.search(r'[?&]id=(\d+)', raw_id)
    if m:
        return int(m.group(1))
    raise ValueError(f"Invalid asset ID format: {raw_id[:50]}")
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import base64

def safe_filename(name):
    return re.sub(r'[^a-zA-Z0-9_\-]', '_', str(name))[:50]

def content_disposition(filename):
    """A Content-Disposition value that survives any filename.
    HTTP header values must be latin-1. Item names are not: a name such as
    "୨୧ : black tank top" slips through str.isalnum() (Unicode digits and
    letters count as alphanumeric), and putting it in the header made the server
    crash *after* the app had already answered 200 (Vercel: FUNCTION_INVOCATION_FAILED).
    Send an ASCII fallback in filename="" and the real name, percent-encoded, in
    filename*= (RFC 5987), which every current browser understands."""
    from urllib.parse import quote
    name = str(filename).replace("\r", " ").replace("\n", " ").strip() or "download"
    ascii_name = re.sub(r'[^A-Za-z0-9._ \-]', '_', name).strip() or "download"
    value = 'attachment; filename="%s"' % ascii_name
    if ascii_name != name:
        value += f"; filename*=UTF-8''{quote(name, safe='')}"
    return value

def safe_error(e, status=500):
    """Log the real exception server-side, return a generic message to the client
    so internal details (paths, library internals, stack traces) never leak out."""
    print(f"[ERROR] {type(e).__name__}: {e}")
    return jsonify({"error": "Internal server error, please try again later."}), status

# ── INLINED MESH CONVERTER (avoids services import issue on Vercel) ──
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class RobloxMesh:
    vertices: list   # list of (x, y, z)
    normals:  list   # list of (nx, ny, nz)
    uvs:      list   # list of (u, v)
    faces:    list   # list of (i0, i1, i2)
    version:  str    = "unknown"
    name:     str    = "mesh"


# ── PARSERS ───────────────────────────────────────────────────────

def _parse_v1(data: bytes) -> RobloxMesh:
    """Version 1.00 — plain ASCII.

    NOTE: real v1.00 files don't reliably put one face per line — some files
    have all face data on a single line (or just a handful of lines), so
    iterating line-by-line and requiring exactly 24 floats per line silently
    dropped every face after the first "lucky" line that happened to match.
    Instead, tokenize the entire post-header body as one continuous stream
    and chunk it into groups of 24 floats (3 vertices × 8 floats each),
    regardless of where the original line breaks fall.
    """
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    # line 0: version, line 1: face count, line 2+: face data (of any line shape)
    body = " ".join(lines[2:])
    tokens = re.split(r"[,\s\[\]]+", body.strip())
    floats = [float(t) for t in tokens if t]

    verts, norms, uvs, faces = [], [], [], []
    # Walk the flat float stream 27 at a time — each chunk is one face's
    # 3 vertices × (position xyz, normal xyz, uv [u,v,w-padding]) = 3 × 9 = 27
    # floats. The UV group has a third, always-zero padding component in the
    # real format (confirmed against independent reverse-engineering docs) —
    # treating it as 2 floats (24/face) silently misaligns every vertex after
    # the first, producing scrambled/spiky geometry instead of a parse error.
    for start in range(0, len(floats) - 26, 27):
        chunk = floats[start:start+27]
        base = len(verts)
        for i in range(3):
            o = i * 9
            verts.append((chunk[o],   chunk[o+1], chunk[o+2]))
            norms.append((chunk[o+3], chunk[o+4], chunk[o+5]))
            uvs.append(  (chunk[o+6], chunk[o+7]))  # chunk[o+8] is the w padding, unused
        faces.append((base, base+1, base+2))

    return RobloxMesh(verts, norms, uvs, faces, version="1.00")


def _parse_v2(data: bytes) -> RobloxMesh:
    """Version 2.00 — binary MeshHeader immediately follows the fixed 13-byte
    "version 2.00\\n" line. There is NO ASCII/newline-terminated header line here —
    the header (sizeof_MeshHeader: uint16, sizeof_Vertex: uint8, sizeof_Face: uint8,
    numVerts: uint32, numFaces: uint32 = 12 bytes total) is raw binary.
    Reading it with buf.readline().decode() (the old approach) is wrong: readline()
    stops at the first 0x0A byte, which shows up constantly inside ordinary binary
    vertex floats, so it silently swallows real vertex bytes into a bogus "header
    line" and then throws a UnicodeDecodeError trying to decode them as UTF-8.
    Ref: devforum.roblox.com/t/roblox-mesh-format/326114,
         github.com/pkhead/rbx-mesh2obj (mesh_v2::MeshHeader)."""
    pos = data.index(b"\n") + 1  # skip "version 2.00\n" (13 bytes, but be tolerant of length)
    sizeof_header, sizeof_vertex, sizeof_face = struct.unpack_from("<HBB", data, pos)
    num_verts, num_faces = struct.unpack_from("<II", data, pos + 4)

    p = pos + sizeof_header
    verts, norms, uvs, faces = [], [], [], []

    for _ in range(num_verts):
        # px py pz  nx ny nz  u v  (+ optional trailing color bytes we don't read)
        px, py, pz, nx, ny, nz, u, v = struct.unpack_from("<ffffffff", data, p)
        verts.append((px, py, pz))
        norms.append((nx, ny, nz))
        uvs.append((u, 1.0 - v))   # flip V axis
        p += sizeof_vertex

    for _ in range(num_faces):
        i0, i1, i2 = struct.unpack_from("<III", data, p)
        faces.append((i0, i1, i2))
        p += sizeof_face

    return RobloxMesh(verts, norms, uvs, faces, version="2.00")


def _parse_v3(data: bytes) -> RobloxMesh:
    """Version 3.00 — binary MeshHeader immediately follows the fixed 13-byte
    "version 3.00\\n" line. Per MaximumADHD's official writeup
    (devforum.roblox.com/t/version-300-of-mesh-format-has-no-public-documentation/287887),
    the v3 MeshHeader is 7 consecutive uint16 fields (14 bytes total):
      sizeof_MeshHeader, sizeof_MeshVertex, sizeof_MeshFace, sizeof_MeshLOD,
      numLODs, numVerts, numFaces.
    As with v2, this is raw binary — NOT an ASCII line — so it must never be read
    with buf.readline().decode()."""
    pos = data.index(b"\n") + 1
    (sizeof_header, sizeof_vertex, sizeof_face, sizeof_lod,
     num_lods, num_verts, num_faces) = struct.unpack_from("<HHHHHHH", data, pos)

    p = pos + sizeof_header
    verts, norms, uvs, faces = [], [], [], []

    for _ in range(num_verts):
        px, py, pz, nx, ny, nz, u, v = struct.unpack_from("<ffffffff", data, p)
        verts.append((px, py, pz))
        norms.append((nx, ny, nz))
        uvs.append((u, 1.0 - v))
        p += sizeof_vertex

    for _ in range(num_faces):
        i0, i1, i2 = struct.unpack_from("<III", data, p)
        faces.append((i0, i1, i2))
        p += sizeof_face

    return RobloxMesh(verts, norms, uvs, faces, version="3.00")



def _parse_v4(data: bytes) -> "RobloxMesh":
    """Version 4.0x — binary header (verified): 24-byte header dgn LOD/bone/subset fields,
    40-byte vertex (9 float pos/normal/uv + 4 byte RGBA color), 12-byte face (3x uint32).
    LOD offsets array (numLods x uint32) adalah BOUNDARY KUMULATIF, bukan length:
    LOD0 = faces[offsets[0]:offsets[1]] (level paling detail).
    Ref: devforum.roblox.com/t/roblox-mesh-format/326114
    """
    pos = data.index(b"\n") + 1  # skip version line (dynamic length)
    header_size = struct.unpack("<H", data[pos:pos+2])[0]
    num_verts = struct.unpack("<I", data[pos+4:pos+8])[0]
    num_faces = struct.unpack("<I", data[pos+8:pos+12])[0]
    num_lods = struct.unpack("<H", data[pos+12:pos+14])[0]

    vstart = pos + header_size
    vertices, normals, uvs = [], [], []
    p = vstart
    for _ in range(num_verts):
        px,py,pz,nx,ny,nz,tu,tv,tw = struct.unpack("<9f", data[p:p+36])
        vertices.append((px,py,pz))
        normals.append((nx,ny,nz))
        uvs.append((tu, 1.0-tv))
        p += 40

    fstart = p
    faces_all = []
    for _ in range(num_faces):
        a,b,c = struct.unpack("<3I", data[p:p+12])
        faces_all.append((a,b,c))
        p += 12

    lod_offsets = []
    for _ in range(num_lods):
        lod_offsets.append(struct.unpack("<I", data[p:p+4])[0])
        p += 4

    if len(lod_offsets) >= 2:
        faces = faces_all[lod_offsets[0]:lod_offsets[1]]
    else:
        faces = faces_all

    return RobloxMesh(vertices=vertices, normals=normals, uvs=uvs, faces=faces, version="4.0x")


def _parse_v6(data: bytes) -> "RobloxMesh":
    """Version 6.00 — chunked format.
    After 'version 6.00\\n': chunks of [type[8], uint32 chunkVersion, uint32 size, data]
    Known chunks: COREMESH v1, LODS, SKINNING, FACS, HSRAVIS.
    Skip unknown chunks by size.
    """
    pos = data.index(b"\n") + 1  # skip version line

    # Parse all chunks
    chunks = []
    while pos + 16 <= len(data):
        chunk_type = data[pos:pos+8].rstrip(b"\x00")
        chunk_version = struct.unpack_from("<I", data, pos + 8)[0]
        chunk_size = struct.unpack_from("<I", data, pos + 12)[0]
        chunk_data_start = pos + 16
        chunk_data_end = chunk_data_start + chunk_size

        if chunk_data_end > len(data):
            raise ValueError(f"Chunk {chunk_type.decode('ascii', errors='replace')} size {chunk_size} exceeds remaining data")

        chunks.append({
            'type': chunk_type,
            'version': chunk_version,
            'size': chunk_size,
            'data': data[chunk_data_start:chunk_data_end],
        })
        pos = chunk_data_end

    # Find COREMESH v1 chunk (geometry)
    coremesh_chunk = None
    lods_chunk = None
    for chunk in chunks:
        if chunk['type'] == b'COREMESH' and chunk['version'] == 1:
            coremesh_chunk = chunk
        elif chunk['type'] == b'LODS':
            lods_chunk = chunk
        # SKINNING, FACS, HSRAVIS - parse-and-skip (ignored for geometry)

    if not coremesh_chunk:
        raise ValueError("COREMESH v1 chunk not found in v6 mesh")

    # Parse COREMESH v1 chunk data
    # Structure similar to v4 but in chunk: header + vertices + faces + LOD offsets
    cdata = coremesh_chunk['data']
    if len(cdata) < 24:
        raise ValueError("COREMESH chunk too small for header")

    header_size = struct.unpack_from("<H", cdata, 0)[0]
    num_verts = struct.unpack_from("<I", cdata, 4)[0]
    num_faces = struct.unpack_from("<I", cdata, 8)[0]
    num_lods = struct.unpack_from("<H", cdata, 12)[0]

    vstart = header_size
    if vstart + num_verts * 40 > len(cdata):
        raise ValueError("COREMESH vertex data truncated")

    vertices, normals, uvs = [], [], []
    p = vstart
    for _ in range(num_verts):
        px, py, pz, nx, ny, nz, tu, tv, tw = struct.unpack_from("<9f", cdata, p)
        vertices.append((px, py, pz))
        normals.append((nx, ny, nz))
        uvs.append((tu, 1.0 - tv))
        p += 40

    # Faces
    if p + num_faces * 12 > len(cdata):
        raise ValueError("COREMESH face data truncated")
    faces_all = []
    for _ in range(num_faces):
        a, b, c = struct.unpack_from("<3I", cdata, p)
        faces_all.append((a, b, c))
        p += 12

    # LOD offsets from COREMESH chunk (cumulative boundaries)
    lod_offsets = []
    if p + num_lods * 4 <= len(cdata):
        for _ in range(num_lods):
            lod_offsets.append(struct.unpack_from("<I", cdata, p)[0])
            p += 4

    # Override with LODS chunk if present (may have different LOD structure)
    if lods_chunk and len(lods_chunk['data']) >= num_lods * 4:
        lod_offsets = []
        for i in range(num_lods):
            lod_offsets.append(struct.unpack_from("<I", lods_chunk['data'], i * 4)[0])

    # Select LOD0 (highest detail)
    if len(lod_offsets) >= 2:
        faces = faces_all[lod_offsets[0]:lod_offsets[1]]
    else:
        faces = faces_all

    return RobloxMesh(vertices=vertices, normals=normals, uvs=uvs, faces=faces, version="6.00")


def _parse_v7_draco_bitstream(data: bytes) -> dict:
    """Version 7.00 — chunked format with COREMESH v2 (Draco compressed).
    Returns dict with Draco bitstream (base64) and metadata.
    Does NOT decode Draco — client-side WASM handles decode.
    """
    pos = data.index(b"\n") + 1  # skip version line

    # Parse all chunks (same chunk format as v6)
    chunks = []
    while pos + 16 <= len(data):
        chunk_type = data[pos:pos+8].rstrip(b"\x00")
        chunk_version = struct.unpack_from("<I", data, pos + 8)[0]
        chunk_size = struct.unpack_from("<I", data, pos + 12)[0]
        chunk_data_start = pos + 16
        chunk_data_end = chunk_data_start + chunk_size

        if chunk_data_end > len(data):
            raise ValueError(f"Chunk {chunk_type.decode('ascii', errors='replace')} size {chunk_size} exceeds remaining data")

        chunks.append({
            'type': chunk_type,
            'version': chunk_version,
            'size': chunk_size,
            'data': data[chunk_data_start:chunk_data_end],
        })
        pos = chunk_data_end

    # Find COREMESH v2 chunk (Draco compressed geometry)
    coremesh_v2_chunk = None
    for chunk in chunks:
        if chunk['type'] == b'COREMESH' and chunk['version'] == 2:
            coremesh_v2_chunk = chunk
            break

    if not coremesh_v2_chunk:
        raise ValueError("COREMESH v2 chunk not found in v7 mesh")

    # Extract Draco bitstream from COREMESH v2
    # Structure: uint32 dracoSize + draco bitstream
    cdata = coremesh_v2_chunk['data']
    if len(cdata) < 4:
        raise ValueError("COREMESH v2 chunk too small for dracoSize")

    draco_size = struct.unpack_from("<I", cdata, 0)[0]
    draco_bitstream = cdata[4:4+draco_size]

    if len(draco_bitstream) != draco_size:
        raise ValueError(f"Draco bitstream size mismatch: expected {draco_size}, got {len(draco_bitstream)}")

    # Encode as base64 for JSON transport
    import base64
    draco_b64 = base64.b64encode(draco_bitstream).decode('ascii')

    return {
        'version': '7.00',
        'draco_bitstream_b64': draco_b64,
        'draco_size': draco_size,
        'chunks_found': [f"{c['type'].decode('ascii', errors='replace')} v{c['version']} ({c['size']} bytes)" for c in chunks],
    }


def parse_mesh(data: bytes, name: str = "mesh") -> RobloxMesh:
    """
    Deteksi versi dan parse mesh Roblox.
    Raises ValueError jika format tidak dikenal.
    """
    if not data:
        raise ValueError("Data mesh kosong")

    header = data[:16].decode("utf-8", errors="replace")

    if "version 1." in header:
        mesh = _parse_v1(data)
    elif "version 2." in header:
        mesh = _parse_v2(data)
    elif "version 4." in header or "version 5." in header:
        # v4.xx/v5.xx - binary header verified, LOD0 extraction
        try:
            mesh = _parse_v4(data)
        except Exception as e:
            # NOTE: previously had unreachable v3/v2 fallback code after this raise
            # (dead code — a `raise` always exits immediately, so it never ran).
            # Raising here surfaces the real v4 parse failure instead of silently
            # producing garbage geometry from a mismatched parser.
            raise ValueError(f"v4 parse failed: {type(e).__name__}: {e}") from e
    elif "version 6." in header:
        # v6.00 - chunked format (COREMESH, LODS, SKINNING, FACS, HSRAVIS)
        mesh = _parse_v6(data)
    elif "version 7." in header:
        # v7.00 - chunked format with COREMESH v2 (Draco compressed)
        # Return dict with Draco bitstream for client-side WASM decode
        return _parse_v7_draco_bitstream(data)
    elif "version 3." in header:
        try:
            mesh = _parse_v3(data)
        except Exception:
            mesh = _parse_v2(data)
    else:
        raise ValueError(f"Format mesh Roblox tidak dikenal: {header[:20]!r}")

    mesh.name = name
    return mesh


# ── EXPORTERS ─────────────────────────────────────────────────────

def mesh_to_obj(mesh: RobloxMesh, mtl_name: Optional[str] = None) -> str:
    """Konversi RobloxMesh ke format OBJ string."""
    lines = [
        f"# Roblox Mesh — {mesh.name}",
        f"# Version: {mesh.version}",
        f"# Vertices: {len(mesh.vertices)}  Faces: {len(mesh.faces)}",
        "",
    ]
    if mtl_name:
        lines += [f"mtllib {mtl_name}.mtl", f"usemtl default", ""]

    lines.append(f"o {mesh.name}")

    for x, y, z in mesh.vertices:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")

    lines.append("")
    for u, v in mesh.uvs:
        lines.append(f"vt {u:.6f} {v:.6f}")

    lines.append("")
    for nx, ny, nz in mesh.normals:
        lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")

    lines.append("")
    for i0, i1, i2 in mesh.faces:
        # OBJ adalah 1-indexed, format: v/vt/vn
        a, b, c = i0+1, i1+1, i2+1
        lines.append(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}")

    return "\n".join(lines)


def mesh_to_gltf(mesh: RobloxMesh) -> dict:
    """Konversi RobloxMesh ke GLTF 2.0 dict (bisa di-json.dumps langsung)."""
    import base64

    # Flatten arrays
    pos_data = b""
    for x, y, z in mesh.vertices:
        pos_data += struct.pack("<fff", x, y, z)

    norm_data = b""
    for nx, ny, nz in mesh.normals:
        norm_data += struct.pack("<fff", nx, ny, nz)

    uv_data = b""
    for u, v in mesh.uvs:
        uv_data += struct.pack("<ff", u, v)

    idx_data = b""
    for i0, i1, i2 in mesh.faces:
        idx_data += struct.pack("<III", i0, i1, i2)

    def b64(b: bytes) -> str:
        return "data:application/octet-stream;base64," + base64.b64encode(b).decode()

    n_verts = len(mesh.vertices)
    n_faces = len(mesh.faces)

    min_pos = [min(v[i] for v in mesh.vertices) for i in range(3)]
    max_pos = [max(v[i] for v in mesh.vertices) for i in range(3)]

    gltf = {
        "asset": {"version": "2.0", "generator": "RobloxDownloader/1.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": mesh.name}],
        "meshes": [{
            "name": mesh.name,
            "primitives": [{
                "attributes": {
                    "POSITION":   0,
                    "NORMAL":     1,
                    "TEXCOORD_0": 2,
                },
                "indices": 3,
                "mode": 4,   # TRIANGLES
            }]
        }],
        "accessors": [
            # 0 POSITION
            {"bufferView": 0, "componentType": 5126, "count": n_verts,
             "type": "VEC3", "min": min_pos, "max": max_pos},
            # 1 NORMAL
            {"bufferView": 1, "componentType": 5126, "count": n_verts, "type": "VEC3"},
            # 2 TEXCOORD_0
            {"bufferView": 2, "componentType": 5126, "count": n_verts, "type": "VEC2"},
            # 3 INDICES
            {"bufferView": 3, "componentType": 5125, "count": n_faces * 3, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0,                      "byteLength": len(pos_data),  "target": 34962},
            {"buffer": 1, "byteOffset": 0,                      "byteLength": len(norm_data), "target": 34962},
            {"buffer": 2, "byteOffset": 0,                      "byteLength": len(uv_data),   "target": 34962},
            {"buffer": 3, "byteOffset": 0,                      "byteLength": len(idx_data),  "target": 34963},
        ],
        "buffers": [
            {"uri": b64(pos_data),  "byteLength": len(pos_data)},
            {"uri": b64(norm_data), "byteLength": len(norm_data)},
            {"uri": b64(uv_data),   "byteLength": len(uv_data)},
            {"uri": b64(idx_data),  "byteLength": len(idx_data)},
        ],
    }
    return gltf


def default_mtl(name: str = "default") -> str:
    return (
        f"newmtl {name}\n"
        "Ka 0.1 0.1 0.1\n"
        "Kd 0.8 0.8 0.8\n"
        "Ks 0.05 0.05 0.05\n"
        "Ns 10\n"
        "d 1\n"
    )
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
# SESSION_SECRET must come from environment; fail clearly if missing in production
session_secret = os.environ.get("SESSION_SECRET")
if not session_secret:
    # Allow fallback only for local development (non-Vercel)
    if os.environ.get("VERCEL") or os.environ.get("PRODUCTION"):
        raise RuntimeError("SESSION_SECRET environment variable is required in production")
    session_secret = secrets.token_hex(32)
    print("[WARN] Using random SESSION_SECRET for development; set SESSION_SECRET in production")
app.secret_key = session_secret
# Flask session cookie settings: HttpOnly, Secure, SameSite=Lax, short lifetime
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,          # requires HTTPS (Vercel provides this)
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=3600,     # 1 hour session lifetime
)

# CORS - izinkan semua request dari browser
@app.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"]  = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    # Security headers
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    _apply_cache_policy(response)
    return response

# ── CACHE POLICY (keeps Vercel "Fast Origin Transfer" down) ──────────
# Every response a function sends to Vercel's edge counts as Fast Origin Transfer.
# If a response says Cache-Control: s-maxage=N, Vercel's CDN keeps it and answers
# repeats itself WITHOUT running the function, so a popular item's ZIP is
# generated once per N seconds instead of once per download.
# Only public, URL-determined GET responses are listed. Anything personal or
# private (/auth/*, /api/custom-catalog*, maintenance, debug) is deliberately
# absent and already sends no-store.
_CACHE_TTL = {
    # item downloads: same item + same query string = same bytes
    "/api/catalog/download-full": 7200,
    "/api/v2/item": 7200,
    "/api/v2/item-batch": 7200,          # GET form only; POSTs are never cached
    "/api/animation/download-bundle": 7200,
    "/api/animation/download-full": 7200,
    "/api/v2/model/download": 7200,
    "/api/audio/download": 7200,
    # raw asset bytes by ID: effectively immutable
    "/api/v2/model/mesh": 86400,
    "/api/v2/model/mesh-union": 86400,
    "/api/v2/model/texture": 86400,
    "/api/catalog/image": 86400,
    "/api/2d/font": 86400,
    "/api/2d/video": 7200,
    # lookups
    "/api/catalog/cages": 7200,
    "/api/catalog/texture-variants": 7200,
    "/api/catalog/info": 600,
    "/api/v2/model/info": 600,
    "/api/animation/info": 600,
    "/api/audio/info": 600,
    "/api/catalog/browse": 300,
    "/api/catalog/items-meta": 600,
    # avatars change when their owner changes outfit: keep these short
    "/api/avatar/info": 120,
    "/api/avatar/wearing": 120,
    "/api/avatar/3d-urls": 120,
    "/api/avatar/download-full": 300,
    "/api/avatar/smart-download": 300,
    "/api/avatar/procedural-download": 300,
    "/api/v2/avatar": 300,
}

def _apply_cache_policy(response):
    """Add Cache-Control: public, s-maxage=N to successful public GET responses.
    Never overrides a header a route already set, never caches errors, requests
    carrying an Authorization header, or ?debug=1 diagnostics."""
    if request.method != "GET" or response.status_code != 200:
        return
    if "Cache-Control" in response.headers:
        return
    if request.headers.get("Authorization") or request.args.get("debug") == "1":
        return
    ttl = _CACHE_TTL.get(request.path)
    if ttl:
        response.headers["Cache-Control"] = f"public, s-maxage={ttl}"

COOKIE  = os.getenv("ROBLOX_COOKIE","")

# ── ROBLOX OAUTH 2.0 CONFIG ──────────────────────────────────────
OAUTH_CLIENT_ID     = os.getenv("ROBLOX_OAUTH_CLIENT_ID", "")
OAUTH_CLIENT_SECRET = os.getenv("ROBLOX_OAUTH_CLIENT_SECRET", "")
OAUTH_REDIRECT_URI  = os.getenv("ROBLOX_OAUTH_REDIRECT_URI", "https://getrbx3d.qzz.io/auth/roblox/callback")
OAUTH_SCOPES        = "openid profile asset:read"
OAUTH_AUTH_URL      = "https://apis.roblox.com/oauth/v1/authorize"
OAUTH_TOKEN_URL     = "https://apis.roblox.com/oauth/v1/token"
OAUTH_USERINFO_URL  = "https://apis.roblox.com/oauth/v1/userinfo"

# Aliases for the new OAuth implementation
ROBLOX_CLIENT_ID     = OAUTH_CLIENT_ID
ROBLOX_CLIENT_SECRET = OAUTH_CLIENT_SECRET
ROBLOX_REDIRECT_URI  = OAUTH_REDIRECT_URI
ROBLOX_SCOPES        = OAUTH_SCOPES
ROBLOX_AUTH_URL      = OAUTH_AUTH_URL
ROBLOX_TOKEN_URL     = OAUTH_TOKEN_URL
ROBLOX_USER_URL      = OAUTH_USERINFO_URL

_cache = {}
CACHE_TTL = 300

def cache_get(key):
    if key in _cache:
        val, ts = _cache[key]
        if time.time() - ts < CACHE_TTL:
            return val
        del _cache[key]
    return None

def cache_set(key, val):
    _cache[key] = (val, time.time())

# ── Best-effort in-memory rate limiting ─────────────────────────────
# NOTE: Vercel serverless containers are ephemeral, so this resets on cold starts
# and isn't shared across containers — it's not a bulletproof/distributed limiter.
# What it DOES protect against: one client rapid-firing many requests against a
# single warm container in a short window (e.g. a script hammering /item-batch),
# which is exactly the pattern that risks getting this server's outbound IP
# flagged by Roblox's Cloudflare protection — which would break the tool for
# every user, not just the one doing it. For real distributed rate limiting
# you'd want Vercel Edge Config / Upstash Redis or similar.
_rate_buckets = {}

def get_client_ip():
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.remote_addr or "unknown"

def check_rate_limit(bucket_name, limit, window_s):
    """Returns a (response, status) tuple to return immediately if the caller is
    over the limit, or None if they're clear to proceed."""
    key = f"{bucket_name}:{get_client_ip()}"
    now = time.time()
    bucket = _rate_buckets.setdefault(key, [])
    while bucket and now - bucket[0] > window_s:
        bucket.pop(0)
    if len(bucket) >= limit:
        retry_after = int(window_s - (now - bucket[0])) + 1
        return jsonify({"error": f"Terlalu banyak permintaan. Coba lagi dalam {retry_after} detik."}), 429
    bucket.append(now)
    return None

API_KEY = os.getenv("ROBLOX_API_KEY","")
# Optional standalone Rust parsing service (see /rust-model-parser) — a real
# rbx-dom-based .rbxm/.rbxmx parser that correctly handles SurfaceAppearance/PBR
# materials, unlike the hand-rolled Python parser below. Purely additive: if this
# isn't set, or the service errors, model_info() falls back to the Python parser
# unchanged. Set to the deployed URL of that separate Vercel project, e.g.
# "https://your-parser-name.vercel.app" (no trailing slash).
MODEL_PARSER_URL = os.getenv("ROBLOX_MODEL_PARSER_URL","").rstrip("/")
TIMEOUT = 15

def oc_headers():
    """Headers for a genuine Open Cloud (apis.roblox.com) request. Per Roblox's own
    published OpenAPI spec, endpoints like /assets/v1/assets/{id} only accept
    x-api-key or OAuth2 — cookie auth is explicitly NOT a valid option for them,
    unlike the classic legacy endpoints (catalog.roblox.com, users.roblox.com, etc.)
    that the rest of this app calls. Without this header those calls silently 401."""
    return {"x-api-key": API_KEY} if API_KEY else {}

def fetch_asset_raw_bytes(asset_id, s, timeout=25):
    """Fetch a Roblox asset's raw file content (.rbxm/.mesh/.png/etc — whatever that
    asset ID actually is). Tries the newer, officially-supported Open Cloud Asset
    Delivery API first (apis.roblox.com/asset-delivery-api — needs ROBLOX_API_KEY
    scoped with legacy-asset:manage), then falls back to the older cookie-authenticated
    assetdelivery.roblox.com domain — so this keeps working even if the key isn't
    configured, just without the extra resilience the Open Cloud path provides.
    Raises on total failure (both paths exhausted).

    IMPORTANT: the Open Cloud endpoint doesn't always return raw bytes directly —
    for some assets it returns a small JSON wrapper like
    {"location": "https://contentdelivery.roblox.com/v1/bytes/...", ...} that has
    to be followed with a second request to get the actual file. Confirmed via
    live testing: earlier code was treating that JSON wrapper itself as if it were
    the file, which silently corrupted every download through this path (varying,
    tiny byte counts, "Invalid file header" downstream — nothing was ever actually
    fetching real content)."""
    if API_KEY:
        try:
            r = s.get(f"https://apis.roblox.com/asset-delivery-api/v1/assetId/{asset_id}",
                       headers=oc_headers(), timeout=timeout)
            if r.status_code == 200 and r.content:
                ctype = r.headers.get("content-type", "")
                looks_like_json = ctype.startswith("application/json") or r.content[:1] == b"{"
                if looks_like_json:
                    try:
                        loc = r.json().get("location")
                    except Exception:
                        loc = None
                    if loc:
                        r2 = s.get(loc, timeout=timeout)
                        if r2.status_code == 200 and r2.content:
                            return r2.content
                    # JSON but no usable location — fall through to legacy path below
                else:
                    return r.content
        except Exception:
            pass
    r = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={asset_id}", timeout=timeout)
    r.raise_for_status()
    return r.content

# ── FONTS ─────────────────────────────────────────────────────────
# A Roblox Font asset ID points to a "Family" JSON manifest listing every
# weight/style ("Face"), each of which references ANOTHER asset ID — the actual
# font binary (.ttf/.otf). Field casing isn't 100% consistent across sources, so
# every lookup below checks multiple plausible key names defensively.
def _extract_font_faces(family_json):
    """Return [{'name','weight','style','asset_id'}] from a parsed Family JSON dict.
    Returns [] if this doesn't look like a font family at all."""
    faces_raw = family_json.get("faces") or family_json.get("Faces") or []
    if not isinstance(faces_raw, list): return []
    out = []
    for f in faces_raw:
        if not isinstance(f, dict): continue
        aid_raw = f.get("assetId") or f.get("AssetId") or f.get("asset_id")
        if not aid_raw: continue
        m = re.search(r"(\d+)", str(aid_raw))
        if not m: continue
        out.append({
            "name": f.get("name") or f.get("Name") or "Face",
            "weight": f.get("weight") or f.get("Weight") or "",
            "style": f.get("style") or f.get("Style") or "",
            "asset_id": int(m.group(1)),
        })
    return out

def fetch_font_package(file_id, s):
    """Fetch a Font Family asset: the manifest JSON + every referenced Face's actual
    font file. Returns (family_name, files:[(filename, bytes), ...]). Raises if this
    asset ID isn't a font family at all (so callers can try something else)."""
    raw = fetch_asset_raw_bytes(file_id, s, timeout=20)
    try:
        family = json.loads(raw)
    except Exception:
        raise Exception("Bukan Font Family JSON yang valid")
    faces = _extract_font_faces(family)
    if not faces:
        raise Exception("Tidak ada Face ditemukan di Font Family ini")

    family_name = family.get("name") or family.get("Name") or f"Font_{file_id}"
    safe_family = "".join(c if c.isalnum() or c in " _-" else "_" for c in family_name).strip() or str(file_id)
    files = [(f"{safe_family}_family.json", raw)]

    for face in faces:
        try:
            font_bytes = fetch_asset_raw_bytes(face["asset_id"], s, timeout=20)
        except Exception:
            continue
        # Sniff TTF/OTF/TTC by magic bytes rather than trusting any extension hint
        if font_bytes[:4] in (b"OTTO",):
            ext = "otf"
        elif font_bytes[:4] in (b"\x00\x01\x00\x00", b"true", b"ttcf"):
            ext = "ttf"
        else:
            ext = "ttf"  # most Roblox faces are TTF; safe default if sniff is inconclusive
        style_part = "_".join(x for x in (face["weight"], face["style"]) if x) or face["name"]
        safe_style = "".join(c if c.isalnum() or c in " _-" else "_" for c in style_part).strip()
        files.append((f"{safe_family}_{safe_style}_{face['asset_id']}.{ext}", font_bytes))

    if len(files) < 2:
        raise Exception("Semua Face gagal diunduh")
    return family_name, files

# ── VIDEOS ────────────────────────────────────────────────────────
# A Roblox Video asset ID resolves to an HLS manifest (.m3u8), not a playable file
# directly — there's a master playlist listing quality variants, each pointing to a
# media playlist that lists the actual .ts segment URLs. We pick the highest-bitrate
# variant, download every segment, and concatenate them in order (MPEG-TS is designed
# to be concatenation-safe). The result plays in VLC/ffmpeg-based players, but isn't a
# polished single .mp4 — that would need an actual ffmpeg remux, which isn't something
# to bundle into a lightweight Vercel Python function.
MAX_VIDEO_SEGMENTS = 400     # safety cap so a huge video can't blow the function's time/memory budget
MAX_VIDEO_BYTES = 180 * 1024 * 1024  # ~180MB cap, well under typical serverless response limits

def _parse_m3u8(text, base_url):
    """Return list of absolute URIs for every non-comment line in an m3u8 playlist,
    resolving relative URIs against base_url."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"): continue
        out.append(line if line.startswith("http") else urljoin(base_url, line))
    return out

def fetch_video_ts(file_id, s):
    """Fetch a Video asset, resolve its HLS manifest chain, download and concatenate
    every segment. Returns (raw_ts_bytes, segment_count). Raises on failure or if the
    asset isn't actually an HLS manifest at all."""
    manifest_url = None
    manifest_text = None
    if API_KEY:
        try:
            oc_url = f"https://apis.roblox.com/asset-delivery-api/v1/assetId/{file_id}"
            r = s.get(oc_url, headers=oc_headers(), timeout=20)
            if r.status_code == 200 and r.text.lstrip().startswith("#EXTM3U"):
                manifest_url, manifest_text = oc_url, r.text
        except Exception: pass
    if manifest_text is None:
        legacy_url = f"https://assetdelivery.roblox.com/v1/asset/?id={file_id}"
        r = s.get(legacy_url, timeout=20)
        r.raise_for_status()
        if not r.text.lstrip().startswith("#EXTM3U"):
            raise Exception("Bukan Video (HLS manifest tidak ditemukan)")
        manifest_url, manifest_text = legacy_url, r.text

    # Master playlist? (lists quality variants, each itself an .m3u8) — pick the
    # highest-bandwidth one. A media playlist (segments directly) has no
    # #EXT-X-STREAM-INF lines, so this loop just won't find any and we fall through.
    variant_url, best_bw = None, -1
    lines = manifest_text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            m = re.search(r"BANDWIDTH=(\d+)", line)
            bw = int(m.group(1)) if m else 0
            if i + 1 < len(lines) and bw > best_bw:
                nxt = lines[i+1].strip()
                if nxt and not nxt.startswith("#"):
                    variant_url = nxt if nxt.startswith("http") else urljoin(manifest_url, nxt)
                    best_bw = bw
    if variant_url:
        r = s.get(variant_url, timeout=20)
        r.raise_for_status()
        manifest_url, manifest_text = variant_url, r.text

    segment_urls = _parse_m3u8(manifest_text, manifest_url)
    if not segment_urls:
        raise Exception("Manifest video kosong — tidak ada segment ditemukan")
    if len(segment_urls) > MAX_VIDEO_SEGMENTS:
        raise Exception(f"Video terlalu panjang untuk diproses (>{MAX_VIDEO_SEGMENTS} segment).")

    segments = [None] * len(segment_urls)
    total_bytes = [0]
    def _dl(i, url):
        r = s.get(url, timeout=20)
        r.raise_for_status()
        return i, r.content
    with ThreadPoolExecutor(max_workers=BATCH_WORKERS) as ex:
        futs = [ex.submit(_dl, i, u) for i, u in enumerate(segment_urls)]
        for fut in as_completed(futs):
            i, content = fut.result()
            segments[i] = content
            total_bytes[0] += len(content)
            if total_bytes[0] > MAX_VIDEO_BYTES:
                raise Exception("Video terlalu besar untuk diproses di server ini.")

    if any(seg is None for seg in segments):
        raise Exception("Sebagian segment video gagal diunduh")
    return b"".join(segments), len(segments)


def parse_rbxmx(data):
    """Parse RBXMX (XML format) Roblox model file.
    Jauh lebih sederhana dari binary RBXM - semua nilai langsung terbaca sebagai teks.
    Return: dict dengan format sama seperti parse_rbxm_binary (compatible dengan model_convert/model_info)
    """
    import xml.etree.ElementTree as ET

    root = ET.fromstring(data.decode('utf-8', 'replace'))

    TARGET_CLASSES = {'MeshPart', 'Part', 'UnionOperation'}
    counts = {'MeshPart': 0, 'Part': 0, 'UnionOperation': 0}
    parts = []
    animation_classes_found = set()

    def get_text(props, tag, attr_name):
        el = props.find(f"{tag}[@name='{attr_name}']")
        return el.text.strip() if el is not None and el.text else None

    def get_float(props, tag, attr_name):
        t = get_text(props, tag, attr_name)
        try: return float(t) if t else 0.0
        except: return 0.0

    def parse_color3uint8(props):
        el = props.find("Color3uint8[@name='Color3uint8']")
        if el is None:
            return [163, 162, 165]
        try:
            # Format: single integer e.g. "10724005" = 0xA39965 = R:163 G:153 B:101
            val = int(el.text.strip())
            r = (val >> 16) & 0xFF
            g = (val >> 8) & 0xFF
            b = val & 0xFF
            return [r, g, b]
        except:
            return [163, 162, 165]

    def parse_cframe(props, cf_name='CFrame'):
        cf = props.find(f"CoordinateFrame[@name='{cf_name}']")
        if cf is None:
            return [0.0, 0.0, 0.0], [1,0,0,0,1,0,0,0,1], "identity-fallback"
        try:
            x = float(cf.find('X').text or 0)
            y = float(cf.find('Y').text or 0)
            z = float(cf.find('Z').text or 0)
            r = [float(cf.find(f'R{i}{j}').text or (1 if i==j else 0)) for i in range(3) for j in range(3)]
            return [x,y,z], r, "decoded"
        except:
            return [0.0,0.0,0.0], [1,0,0,0,1,0,0,0,1], "identity-fallback"

    def parse_vector3(props, attr_name):
        el = props.find(f"Vector3[@name='{attr_name}']")
        if el is None:
            return [1.0, 1.0, 1.0]
        try:
            return [float(el.find('X').text or 1), float(el.find('Y').text or 1), float(el.find('Z').text or 1)]
        except:
            return [1.0, 1.0, 1.0]

    for item in root.iter('Item'):
        cls = item.get('class')
        if cls in ANIMATION_CLASSES:
            animation_classes_found.add(cls)
        if cls not in TARGET_CLASSES:
            continue
        counts[cls] = counts.get(cls, 0) + 1
        props = item.find('Properties')
        if props is None:
            continue

        name = get_text(props, 'string', 'Name') or cls
        pos, rot_val, rot_status = parse_cframe(props, 'CFrame')
        size = parse_vector3(props, 'size')
        color = parse_color3uint8(props)

        mesh_id = None
        texture_id = None
        if cls == 'MeshPart':
            mesh_id = get_text(props, 'string', 'MeshId')
            texture_id = get_text(props, 'string', 'TextureID')

        parts.append({
            "name": name,
            "className": cls,
            "meshId": mesh_id,
            "textureId": texture_id,
            "position": {"status": "decoded", "value": [round(v,4) for v in pos]},
            "size": {"status": "decoded", "value": [round(v,4) for v in size]},
            "rotation": {"status": rot_status, "value": [round(v,6) for v in rot_val], "rawRotationId": None},
            "color": {"status": "decoded", "value": color}
        })

    return {
        "meshPartCount": counts['MeshPart'],
        "partCount": counts['Part'],
        "unionCount": counts['UnionOperation'],
        "parts": parts,
        "animationClassesFound": sorted(animation_classes_found)
    }



# ── CSGMDL V5 PARSER (Union/CSG geometry) ────────────────────────
# Format reverse-engineered from krakow10/rbx_mesh (Rust)
# V5 magic: obfuscated "CSGMDL\x05\x00\x00\x00" XOR NOISE
# Body after magic: RAW (no XOR), unlike V2/V4

CSGMDL_V5_MAGIC = b"\x15\x7d\x29\x15\x75\x6c\x35\x04\x34\x69"
CSGMDL_V4_MAGIC = b"\x15\x7d\x29\x15\x75\x6c\x34\x04\x34\x69"
CSGMDL_V2_MAGIC = b"\x15\x7d\x29\x15\x75\x6c\x32\x04\x34\x69"

CSGMDL_OBFUSCATION_NOISE = bytes([
    86,46,110,88,49,32,48,4,52,105,12,119,12,1,94,0,26,96,55,105,29,82,43,7,79,36,89,101,83,4,122
])

def _csgmdl_deobfuscate(data, start_offset):
    """XOR deobfuscation for V2/V4 body (NOT needed for V5 body)."""
    result = bytearray(data)
    noise = CSGMDL_OBFUSCATION_NOISE
    for i in range(len(result)):
        result[i] ^= noise[(start_offset + i) % 31]
    return bytes(result)

def _decode_csgmdl_faces_v5(vertex_data, expected_count):
    """Decode delta-encoded face indices (state machine from v5.rs)."""
    indices = []
    it = iter(vertex_data)
    index_out = 0
    for _ in range(expected_count):
        v0 = next(it)
        if v0 < 64:
            offset = v0
        elif v0 < 128:
            offset = v0 - 128
        else:
            v1 = next(it)
            v2 = next(it)
            offset = int.from_bytes([v2, v1, v0 - 128, 0], 'little', signed=True)
        index_out = (index_out + offset) & 0xFFFFFFFF
        indices.append(index_out & 0x007FFFFF)
    return indices

def parse_csgmdl(data):
    """Parse CSGMDL Union geometry (V2/V4/V5).
    Returns dict: {version, vertices:[(x,y,z),...], faces:[(a,b,c),...], vertex_count, face_count}
    Raises ValueError if format not recognized or parse fails.
    """
    if len(data) < 10:
        raise ValueError("Data terlalu kecil untuk CSGMDL")

    magic = data[:10]

    if magic == CSGMDL_V5_MAGIC:
        return _parse_csgmdl_v5(data)
    elif magic == CSGMDL_V4_MAGIC:
        return _parse_csgmdl_v2_v4(data, version=4)
    elif magic == CSGMDL_V2_MAGIC:
        return _parse_csgmdl_v2_v4(data, version=2)
    else:
        raise ValueError(f"Magic CSGMDL tidak dikenal: {magic[:10].hex()}")

def _parse_csgmdl_v5(data):
    """Parse CSGMDL V5 - body is NOT obfuscated after magic."""
    p = 10  # skip magic

    pos_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    positions = []
    for _ in range(pos_count):
        x, y, z = struct.unpack("<3f", data[p:p+12]); p += 12
        positions.append((x, y, z))

    normals_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    normals_len = struct.unpack("<I", data[p:p+4])[0]; p += 4
    p += normals_count * 6  # QuantizedF32x3 = [i16;3] = 6 bytes

    color_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    p += color_count * 4

    normal_id_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    p += normal_id_count  # u8 each

    tex_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    p += tex_count * 8  # [f32;2] = 8 bytes

    tangents_count = struct.unpack("<H", data[p:p+2])[0]; p += 2
    tangents_len = struct.unpack("<I", data[p:p+4])[0]; p += 4
    p += tangents_count * 6

    # Faces5
    vertex_count = struct.unpack("<I", data[p:p+4])[0]; p += 4
    vertex_data_len = struct.unpack("<I", data[p:p+4])[0]; p += 4
    vertex_data = data[p:p+vertex_data_len]; p += vertex_data_len

    range_marker_count = data[p]; p += 1
    range_markers = []
    for _ in range(range_marker_count):
        range_markers.append(struct.unpack("<I", data[p:p+4])[0]); p += 4

    indices = _decode_csgmdl_faces_v5(vertex_data, vertex_count)

    # Use LOD0 = indices[range_markers[0]:range_markers[1]] if available
    if len(range_markers) >= 2:
        faces_indices = indices[range_markers[0]:range_markers[1]]
    else:
        faces_indices = indices

    faces = [(faces_indices[i], faces_indices[i+1], faces_indices[i+2])
             for i in range(0, len(faces_indices)-2, 3)]

    return {
        "version": "V5",
        "vertices": positions,
        "faces": faces,
        "vertex_count": len(positions),
        "face_count": len(faces)
    }

def _parse_csgmdl_v2_v4(data, version):
    """Parse CSGMDL V2/V4 - body IS obfuscated after magic (XOR with noise)."""
    raw = _csgmdl_deobfuscate(data[10:], start_offset=10)
    p = 0

    # Hash: 32 bytes
    p += 32

    # Mesh2: vertex_count u32, magic 84 u32, vertices, face_count u32, faces
    vertex_count = struct.unpack("<I", raw[p:p+4])[0]; p += 4
    magic84 = struct.unpack("<I", raw[p:p+4])[0]; p += 4  # should be 84

    # Vertex = pos[f32;3] + norm[f32;3] + color[u8;4] + normal_id u32 + tex[f32;2]
    #        + tangent magic 0u128 (16 bytes) + magic 0u128 (16 bytes) = 84 bytes total
    positions = []
    for _ in range(vertex_count):
        x, y, z = struct.unpack("<3f", raw[p:p+12])
        positions.append((x, y, z))
        p += 84  # full vertex size

    face_count_raw = struct.unpack("<I", raw[p:p+4])[0]; p += 4
    face_count = face_count_raw // 3
    faces = []
    for _ in range(face_count):
        a, b, c = struct.unpack("<3I", raw[p:p+12])
        faces.append((a, b, c)); p += 12

    if version == 4:
        unknown_count = struct.unpack("<I", raw[p:p+4])[0]; p += 4
        p += unknown_count * 4

    return {
        "version": f"V{version}",
        "vertices": positions,
        "faces": faces,
        "vertex_count": len(positions),
        "face_count": len(faces)
    }

def csgmdl_to_obj(mesh_data, name="union_mesh"):
    """Convert parsed CSGMDL data to OBJ string."""
    lines = [f"# CSG Union mesh - {mesh_data['version']} ({mesh_data['vertex_count']} verts, {mesh_data['face_count']} faces)"]
    lines.append(f"o {name}")
    for x, y, z in mesh_data["vertices"]:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for a, b, c in mesh_data["faces"]:
        lines.append(f"f {a+1} {b+1} {c+1}")
    return "\n".join(lines)


# ── INLINED RBXM PARSER (avoids services.rbxm_parser import issue on Vercel) ──
class RBXMParseError(Exception):
    pass


def parse_chunks(data):
    if data[:8] != b"<roblox!":
        raise RBXMParseError("Bukan format RBXM binary (mungkin XML/rbxmx atau tipe asset lain)")
    num_types = struct.unpack("<I", data[16:20])[0]
    num_instances = struct.unpack("<I", data[20:24])[0]

    offset = 32
    chunks = []
    while offset < len(data):
        name = data[offset:offset+4].rstrip(b"\x00").decode("ascii", "replace")
        cl = struct.unpack("<I", data[offset+4:offset+8])[0]
        ul = struct.unpack("<I", data[offset+8:offset+12])[0]
        bs = offset + 16
        if cl == 0:
            body = data[bs:bs+ul]
            be = bs + ul
        else:
            body = lz4.block.decompress(data[bs:bs+cl], uncompressed_size=ul)
            be = bs + cl
        chunks.append((name, body))
        offset = be
        if name == "END":
            break
    return chunks, num_types, num_instances


def _read_interleaved_be_u32(buf, count):
    out = []
    for i in range(count):
        b0, b1, b2, b3 = buf[i], buf[count+i], buf[2*count+i], buf[3*count+i]
        out.append((b0 << 24) | (b1 << 16) | (b2 << 8) | b3)
    return out


def _ror1(u32):
    return (u32 >> 1) | ((u32 & 1) << 31)


def decode_f32_array(buf, count):
    """VERIFIED: interleaved byte-plane transpose + ROR1 bit rotation -> BE float32."""
    raw = _read_interleaved_be_u32(buf, count)
    return [struct.unpack(">f", struct.pack(">I", _ror1(v)))[0] for v in raw]


def read_referent_array(buf, count):
    """VERIFIED: used for INST instance ID lists."""
    raw = _read_interleaved_be_u32(buf, count)
    out = []
    last = 0
    for v in raw:
        sv = v if v < 2**31 else v - 2**32
        last = (last + sv) & 0xFFFFFFFF
        out.append(last if last < 2**31 else last - 2**32)
    return out


def parse_inst_chunks(chunks):
    """VERIFIED. Returns {type_id: {class_name, count, referents, is_service}}"""
    type_map = {}
    for name, body in chunks:
        if name != "INST":
            continue
        pos = 0
        type_id = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        nl = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        class_name = body[pos:pos+nl].decode("utf-8"); pos += nl
        is_service = body[pos]; pos += 1
        n = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        referents = []
        if n > 0:
            referents = read_referent_array(body[pos:pos+n*4], n)
        type_map[type_id] = {"class_name": class_name, "count": n, "referents": referents, "is_service": is_service}
    return type_map


def find_prop_chunk(chunks, type_id, prop_name):
    for name, body in chunks:
        if name != "PROP":
            continue
        pos = 0
        tid = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        nl = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        pname = body[pos:pos+nl].decode("utf-8", "replace"); pos += nl
        dtype = body[pos]; pos += 1
        if tid == type_id and pname == prop_name:
            return dtype, body[pos:]
    return None, None


def decode_string_array(raw, count):
    """VERIFIED: sequential length-prefixed UTF8."""
    pos = 0
    out = []
    for _ in range(count):
        slen = struct.unpack("<I", raw[pos:pos+4])[0]; pos += 4
        out.append(raw[pos:pos+slen].decode("utf-8", "replace"))
        pos += slen
    return out


# Property type byte values, per rbx-dom's binary format spec ordering.
# PROP_TYPE_STRING is exercised constantly by this codebase (Name, MeshId in most files) so it's effectively
# VERIFIED. PROP_TYPE_SHARED_STRING is UNVERIFIED here - inferred from the public spec's enum ordering, not
# confirmed against a real file in this environment (no network access to fetch a live asset and test).
PROP_TYPE_STRING = 0x01
PROP_TYPE_SHARED_STRING = 0x1C


def parse_shared_strings(chunks):
    """UNVERIFIED (best-effort per rbx-dom binary.md "SSTR" chunk spec, not tested against a live file here).
    Layout: version:u32, num_entries:u32, then per entry: md5_hash[16 bytes] (unused for lookup - shared
    strings are referenced by table index, not hash), length:u32, data[length] (raw string bytes, plain
    sequential - not interleaved, since SSTR is a single flat table rather than a per-instance property array).
    Returns an ordered list of raw bytes, or [] if there's no SSTR chunk (older/simpler files won't have one)."""
    for name, body in chunks:
        if name != "SSTR":
            continue
        try:
            pos = 0
            _version = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
            num_entries = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
            entries = []
            for _ in range(num_entries):
                pos += 16  # md5 hash, not needed for index-based lookup
                length = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
                entries.append(body[pos:pos+length])
                pos += length
            return entries
        except Exception:
            # Malformed/unexpected SSTR layout - degrade to "no shared strings" rather than crash the parse.
            return []
    return []


def decode_shared_string_array(raw, count, sstrings):
    """UNVERIFIED (best-effort, not tested against a live file here - no network access in this environment).
    Assumed layout: plain interleaved u32 indices (same byte-plane-transpose convention used elsewhere for
    fixed-size property arrays in this format, no delta/zigzag) into the SSTR table built by
    parse_shared_strings(). Returns [''] * count on any decode failure so callers can treat it as "no value"
    rather than propagating a crash or garbage bytes."""
    if not sstrings:
        return [""] * count
    try:
        idxs = _read_interleaved_be_u32(raw, count)
    except Exception:
        return [""] * count
    out = []
    for idx in idxs:
        if 0 <= idx < len(sstrings):
            try:
                out.append(sstrings[idx].decode("utf-8", "replace"))
            except Exception:
                out.append("")
        else:
            out.append("")
    return out


def decode_string_like_prop(chunks, type_id, prop_name, count, sstrings):
    """dtype-aware replacement for blindly calling decode_string_array() on MeshId/TextureID/AssetId.
    Previously this codebase assumed every 'string-like' property was PROP_TYPE_STRING, which silently fed
    raw SharedString-table-index bytes into the literal-string decoder whenever Studio deduped a repeated
    value (this is the likely cause of TextureID resolving to garbage / failing to download, while MeshId -
    rarely deduped since meshes are usually unique per-part - kept working).
    Returns (values, dtype) - values is list[str|None] length count; dtype is exposed to the API response
    for debugging/reporting since the SharedString path here is unverified."""
    dtype, raw = find_prop_chunk(chunks, type_id, prop_name)
    if raw is None:
        return [None] * count, dtype
    if dtype == PROP_TYPE_STRING:
        vals = decode_string_array(raw, count)
    elif dtype == PROP_TYPE_SHARED_STRING:
        vals = decode_shared_string_array(raw, count, sstrings)
    else:
        # Unrecognized type for what should be a string-like prop - don't guess and feed garbage downstream,
        # just report no value so the frontend skips it cleanly instead of hitting a bogus download.
        vals = [None] * count
    return [v if v else None for v in vals], dtype


def decode_vector3_array(raw, count):
    """VERIFIED: 3x interleaved+ROR1 f32 arrays -> (x,y,z) tuples."""
    plane = count * 4
    xs = decode_f32_array(raw[0:plane], count)
    ys = decode_f32_array(raw[plane:plane*2], count)
    zs = decode_f32_array(raw[plane*2:plane*3], count)
    return list(zip(xs, ys, zs))


def decode_color3uint8_array(raw, count):
    """UNVERIFIED layout - best-effort sequential RGB triplets."""
    out = []
    for i in range(count):
        if i*3+2 < len(raw):
            out.append((raw[i*3], raw[i*3+1], raw[i*3+2]))
        else:
            out.append((163, 162, 165))
    return out


# Official 24-entry special rotation ID table (rbx-dom binary.md spec, "Version 0").
# Rotations in degrees, applied in composite order Y -> X -> Z.
ROTATION_ID_TABLE = {
    0x02: (0, 0, 0),     0x03: (90, 0, 0),    0x05: (0, 180, 180), 0x06: (-90, 0, 0),
    0x07: (0, 180, 90),  0x09: (0, 90, 90),   0x0a: (0, 0, 90),    0x0c: (0, -90, 90),
    0x0d: (-90, -90, 0), 0x0e: (0, -90, 0),   0x10: (90, -90, 0),  0x11: (0, 90, 180),
    0x14: (0, 180, 0),   0x15: (-90, -180, 0),0x17: (0, 0, 180),   0x18: (90, 180, 0),
    0x19: (0, 0, -90),   0x1b: (0, -90, -90), 0x1c: (0, -180, -90),0x1e: (0, 90, -90),
    0x1f: (90, 90, 0),   0x20: (0, 90, 0),    0x22: (-90, 90, 0),  0x23: (0, -90, 180),
}

def _euler_yxz_to_matrix(rx_deg, ry_deg, rz_deg):
    """Build 3x3 rotation matrix from Euler angles, composite order Y->X->Z (R = Rz @ Rx @ Ry)."""
    import math
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = [[1,0,0],[0,cx,-sx],[0,sx,cx]]
    Ry = [[cy,0,sy],[0,1,0],[-sy,0,cy]]
    Rz = [[cz,-sz,0],[sz,cz,0],[0,0,1]]
    def matmul(A,B):
        return [[sum(A[i][k]*B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    R = matmul(matmul(Rz, Rx), Ry)
    return [R[0][0],R[0][1],R[0][2], R[1][0],R[1][1],R[1][2], R[2][0],R[2][1],R[2][2]]


def decode_cframe_full(raw, count):
    """
    VERIFIED CORRECT (confirmed via official rbx-dom spec + empirical byte-accounting match).
    Structure is SEQUENTIAL per-instance: [ID_0][matrix_0 if ID_0==0][ID_1][matrix_1 if ID_1==0]...
    followed by a separate Position Vector3 array (interleaved+Roblox-float, trailing count*12 bytes).
    Raw matrix (ID==0) is plain little-endian sequential float32, NOT interleaved/transformed.
    ID!=0 uses the 24-entry ROTATION_ID_TABLE (official spec) converted to a matrix via Euler angles.
    Returns: positions (list of (x,y,z)), rotations (list of dicts: status/value/rawRotationId)
    """
    p = 0
    rotation_ids = []
    raw_matrices = {}
    for i in range(count):
        rid = raw[p]; p += 1
        rotation_ids.append(rid)
        if rid == 0:
            raw_matrices[i] = raw[p:p+36]
            p += 36

    pos_block = raw[-(count * 12):]
    positions = decode_vector3_array(pos_block, count)

    rotations = []
    for i in range(count):
        rid = rotation_ids[i]
        if rid == 0:
            m = raw_matrices[i]
            vals = [struct.unpack("<f", m[j*4:j*4+4])[0] for j in range(9)]
            rotations.append({"status": "decoded", "value": [round(v,6) for v in vals], "rawRotationId": 0})
        elif rid in ROTATION_ID_TABLE:
            rx, ry, rz = ROTATION_ID_TABLE[rid]
            vals = _euler_yxz_to_matrix(rx, ry, rz)
            rotations.append({"status": "decoded", "value": [round(v,6) for v in vals], "rawRotationId": rid})
        else:
            rotations.append({"status": "unknown-id", "value": [1,0,0,0,1,0,0,0,1], "rawRotationId": rid})

    return positions, rotations


def decode_bool_array(raw, count):
    return [bool(b) for b in raw[:count]]


# ── PART SHAPE + SPECIALMESH LINKING ────────────────────────────────
# VERIFIED against a real R6 rig .rbxm: Part.shape is stored as a
# byte-plane-transposed uint32 array (same trick as decode_f32_array,
# minus the ROR1 rotation). Enum.PartType only has 3 members and this
# has been stable for years: Ball=0, Block=1, Cylinder=2.
_PART_SHAPE_NAMES = {0: "Ball", 1: "Block", 2: "Cylinder"}

# Classes that only ever show up in animation/pose assets (KeyframeSequence packs,
# baked rig previews, etc). If any of these are present, the file isn't a static
# Model/prop at all -- it's an animation asset that happens to embed a dummy rig
# (usually named things like "Thumbnail [delete me]") to preview the keyframes.
# The Model Assets pipeline only understands MeshPart/Part/UnionOperation geometry,
# so instead of silently rendering that dummy rig's raw saved Part CFrames (which
# produces a scattered pile of boxes frozen mid-pose), we detect and reject it with
# an explicit reason.
ANIMATION_CLASSES = {
    "KeyframeSequence", "Keyframe", "Pose", "Motor6D", "Animation",
    # newer CurveAnimation format (see the CurveAnimation->BVH/GLTF exporter below) --
    # without these, a raw CurveAnimation asset ID (not routed through the thin
    # "Animation" stub) slipped past this check entirely in every feature that
    # relies on it, not just the one that surfaced the bug.
    "CurveAnimation", "EulerRotationCurve", "Vector3Curve", "FloatCurve",
    "MarkerCurve", "AnimationRigData",
}


def detect_animation_classes(type_map):
    """type_map: {type_id: {"class_name": str, "count": int, ...}} from parse_inst_chunks.
    Returns sorted list of animation-only class names present, or [] if none."""
    found = {info["class_name"] for info in type_map.values() if info["class_name"] in ANIMATION_CLASSES}
    return sorted(found)

def decode_part_shapes_and_meshes(chunks, type_map):
    """Returns (shape_by_referent, specialmesh_by_part_referent).

    Most rigs (R6/legacy R15) give body parts a plain className="Part"
    with Shape=Block, and rely on a child SpecialMesh instance to define
    the *actual* visual shape (built-in Head mesh, or a custom FileMesh
    asset). Without decoding SpecialMesh + the PRNT (parent) chunk, we
    have no way to know a Part has an overriding mesh at all — every
    Part just falls back to a plain box using its bounding-box size,
    which is why rigs render as chunky overlapping cubes.
    Only MeshType 0 (Head) and 5 (FileMesh) are verified against a real
    file; anything else is left as None so the caller can fall back to
    the existing box-render behavior instead of guessing.
    """
    MESHTYPE_NAMES = {0: "Head", 5: "FileMesh"}

    shape_by_referent = {}
    specialmesh_by_part = {}

    part_tid = specialmesh_tid = None
    for tid, info in type_map.items():
        if info["class_name"] == "Part": part_tid = tid
        elif info["class_name"] == "SpecialMesh": specialmesh_tid = tid

    if part_tid is not None:
        referents = type_map[part_tid]["referents"]
        count = len(referents)
        if count > 0:
            _, shape_raw = find_prop_chunk(chunks, part_tid, "shape")
            if shape_raw:
                raw_vals = _read_interleaved_be_u32(shape_raw, count)
                for ref, v in zip(referents, raw_vals):
                    shape_by_referent[ref] = _PART_SHAPE_NAMES.get(v, "Block")

    if specialmesh_tid is not None and part_tid is not None:
        sm_referents = type_map[specialmesh_tid]["referents"]
        count = len(sm_referents)
        if count > 0:
            _, meshid_raw = find_prop_chunk(chunks, specialmesh_tid, "MeshId")
            mesh_ids = decode_string_array(meshid_raw, count) if meshid_raw else [""] * count

            _, texid_raw = find_prop_chunk(chunks, specialmesh_tid, "TextureId")
            texture_ids = decode_string_array(texid_raw, count) if texid_raw else [""] * count

            _, meshtype_raw = find_prop_chunk(chunks, specialmesh_tid, "MeshType")
            mesh_types = _read_interleaved_be_u32(meshtype_raw, count) if meshtype_raw else [1] * count

            _, scale_raw = find_prop_chunk(chunks, specialmesh_tid, "Scale")
            scales = decode_vector3_array(scale_raw, count) if scale_raw else [(1.0, 1.0, 1.0)] * count

            _, offset_raw = find_prop_chunk(chunks, specialmesh_tid, "Offset")
            offsets = decode_vector3_array(offset_raw, count) if offset_raw else [(0.0, 0.0, 0.0)] * count

            child_to_parent = {}
            for name, body in chunks:
                if name == "PRNT":
                    pos = 1
                    pcount = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
                    children = read_referent_array(body[pos:pos+pcount*4], pcount); pos += pcount*4
                    parents  = read_referent_array(body[pos:pos+pcount*4], pcount)
                    child_to_parent = dict(zip(children, parents))
                    break

            part_referents_set = set(type_map[part_tid]["referents"])

            for i, ref in enumerate(sm_referents):
                parent_ref = child_to_parent.get(ref)
                if parent_ref in part_referents_set:
                    mtype_name = MESHTYPE_NAMES.get(mesh_types[i])
                    if mtype_name is None:
                        continue  # unverified MeshType — skip rather than guess
                    specialmesh_by_part[parent_ref] = {
                        "meshType": mtype_name,
                        "meshId": mesh_ids[i] or None,
                        "textureId": texture_ids[i] or None,
                        "scale": [round(v, 4) for v in scales[i]],
                        "offset": [round(v, 4) for v in offsets[i]],
                    }

    return shape_by_referent, specialmesh_by_part


# Cloudscraper dengan cookie Roblox
import cloudscraper as _cs
_scraper = None
def get_scraper():
    global _scraper
    if _scraper is None:
        _scraper = _cs.create_scraper()
        if COOKIE:
            _scraper.cookies.set(".ROBLOSECURITY", COOKIE, domain=".roblox.com")
    return _scraper

def handle_roblox_error(e, context="request"):
    """Generate pesan error yang jelas untuk 401/403/timeout dari Roblox API"""
    msg = str(e)
    if "401" in msg or "Unauthorized" in msg:
        return jsonify({
            "error": f"Cookie Roblox tidak valid atau sudah expired (401). Update ROBLOX_COOKIE di environment variables.",
            "code": "COOKIE_EXPIRED",
            "context": context
        }), 401
    if "403" in msg or "Forbidden" in msg:
        return jsonify({
            "error": f"Akses ditolak oleh Roblox CDN (403). Bisa karena rate limit atau Cloudflare challenge gagal. Coba lagi dalam beberapa saat.",
            "code": "CLOUDFLARE_BLOCKED",
            "context": context
        }), 403
    if "timeout" in msg.lower() or "timed out" in msg.lower():
        return jsonify({
            "error": f"Request ke Roblox timeout. Server Roblox lambat merespons, coba lagi.",
            "code": "TIMEOUT",
            "context": context
        }), 504
    return jsonify({"error": msg, "context": context}), 500

def hdr(auth=False):
    h = {"User-Agent":"Mozilla/5.0","Accept":"application/json"}
    if auth and COOKIE: h["Cookie"] = f".ROBLOSECURITY={COOKIE}"
    if API_KEY: h["x-api-key"] = API_KEY
    return h

def rget(url):
    # Cookie hanya untuk assetdelivery (download asset privat)
    needs_auth = "assetdelivery.roblox.com" in url or "rbxcdn.com" in url
    with httpx.Client(timeout=TIMEOUT,follow_redirects=True) as c:
        r = c.get(url,headers=hdr(auth=needs_auth)); r.raise_for_status(); return r.json()

def rget_bytes(url):
    needs_auth = "assetdelivery.roblox.com" in url or "rbxcdn.com" in url
    with httpx.Client(timeout=30,follow_redirects=True) as c:
        r = c.get(url,headers=hdr(auth=needs_auth)); r.raise_for_status(); return r.content

def rpost(url,body):
    with httpx.Client(timeout=TIMEOUT) as c:
        r = c.post(url,json=body,headers=hdr()); r.raise_for_status(); return r.json()

def resolve(user):
    if user.isdigit(): return int(user)
    d = rpost("https://users.roblox.com/v1/usernames/users",{"usernames":[user],"excludeBannedUsers":False})
    u = d.get("data",[])
    if not u: raise ValueError(f"Username '{user}' tidak ditemukan")
    return u[0]["id"]

def rget_cdn(url):
    """Download file dari Roblox CDN pakai cloudscraper"""
    s = get_scraper()
    r = s.get(url, timeout=30)
    r.raise_for_status()
    return r.content

def get_3d_manifest(uid, retries=3):
    url = f"https://thumbnails.roblox.com/v1/users/avatar-3d?userId={uid}"
    for i in range(retries):
        try:
            s = get_scraper()
            r = s.get(url, timeout=15)
            if r.status_code != 200:
                print(f"[3d manifest] status {r.status_code}: {r.text[:100]}")
                time.sleep(1)
                continue
            d = r.json()
            print(f"[3d manifest] response: {str(d)[:150]}")

            # Format 1: {"state":"Completed","imageUrl":"..."}
            if d.get("state") == "Completed" and d.get("imageUrl"):
                return d["imageUrl"]

            # Format 2: {"data":[{"state":"Completed","imageUrl":"..."}]}
            item = (d.get("data") or [None])[0]
            if item and item.get("state") == "Completed":
                return item["imageUrl"]
            if item and item.get("state") == "Blocked":
                return None

            time.sleep(3)
        except Exception as e:
            print(f"[3d manifest attempt {i+1}] {e}")
            time.sleep(2)
    return None

COLORS={1:"#F2F3F3",21:"#C4281C",23:"#0D69AC",24:"#F5CD2F",26:"#1B2A35",
        37:"#4B9748",101:"#DA867A",102:"#6E99CA",194:"#A3A2A5",208:"#C8C8C8",
        1001:"#FFCC99",1004:"#E8A87C",1006:"#C07A55",1008:"#7A4428"}

def bc(cid):
    h=COLORS.get(cid,"#A3A2A5").lstrip("#")
    return tuple(int(h[i:i+2],16)/255 for i in(0,2,4))

def procedural(av,name,rig=None):
    """Block-model avatar built from body colors/scales. `rig` ("R6"/"R15")
    overrides the avatar's own body type -- that is how R6 <-> R15 conversion
    works here: same user colors/scales, other block layout."""
    sc=av.get("scales",{}); bco=av.get("bodyColors",{})
    rt=rig if rig in ("R6","R15") else av.get("playerAvatarType","R6")
    W=sc.get("width",1);H=sc.get("height",1);HD=sc.get("head",1);D=sc.get("depth",1)
    p=[]
    # Every part touches its neighbours and both rigs stand on y=0, so the two
    # body types line up when imported side by side. Sizes are unchanged; only
    # positions were fixed (the R6 head used to float a full stud above the
    # torso, R15 had gaps at elbows/knees/shoulders and hovered above the ground).
    if rt!="R15":
        # feet 0-2, torso 2-4, head sits on the torso (bottom at 4)
        p=[("Head",bco.get("headColorId",1004),0,4*H+0.6*HD,0,1.2*HD,1.2*HD,1.2*HD),
           ("Torso",bco.get("torsoColorId",23),0,3*H,0,2*W,2*H,D),
           ("LArm",bco.get("leftArmColorId",1004),-1.5*W,3*H,0,W,2*H,D),
           ("RArm",bco.get("rightArmColorId",1004),1.5*W,3*H,0,W,2*H,D),
           ("LLeg",bco.get("leftLegColorId",194),-0.5*W,H,0,W,2*H,D),
           ("RLeg",bco.get("rightLegColorId",194),0.5*W,H,0,W,2*H,D)]
    else:
        # stack (in H): lower leg 0-1.2, upper leg 1.2-2.5, lower torso 2.5-3.4,
        # upper torso 3.4-4.8, head from 4.8; arms hang from the top of the
        # upper torso (upper arm 3.6-4.8, lower arm 2.5-3.6) beside it at 1.45*W.
        p=[("Head",bco.get("headColorId",1004),0,4.8*H+0.6*HD,0,1.2*HD,1.2*HD,1.1*HD),
           ("UpTorso",bco.get("torsoColorId",23),0,4.1*H,0,2*W,1.4*H,D),
           ("LoTorso",bco.get("torsoColorId",23),0,2.95*H,0,1.8*W,0.9*H,0.9*D),
           ("LUpArm",bco.get("leftArmColorId",1004),-1.45*W,4.2*H,0,0.9*W,1.2*H,0.9*D),
           ("LLoArm",bco.get("leftArmColorId",1004),-1.45*W,3.05*H,0,0.85*W,1.1*H,0.85*D),
           ("RUpArm",bco.get("rightArmColorId",1004),1.45*W,4.2*H,0,0.9*W,1.2*H,0.9*D),
           ("RLoArm",bco.get("rightArmColorId",1004),1.45*W,3.05*H,0,0.85*W,1.1*H,0.85*D),
           ("LUpLeg",bco.get("leftLegColorId",194),-0.55*W,1.85*H,0,0.9*W,1.3*H,0.9*D),
           ("LLoLeg",bco.get("leftLegColorId",194),-0.55*W,0.6*H,0,0.85*W,1.2*H,0.85*D),
           ("RUpLeg",bco.get("rightLegColorId",194),0.55*W,1.85*H,0,0.9*W,1.3*H,0.9*D),
           ("RLoLeg",bco.get("rightLegColorId",194),0.55*W,0.6*H,0,0.85*W,1.2*H,0.85*D)]
    def box(cx,cy,cz,w,h,d):
        hx,hy,hz=w/2,h/2,d/2
        v=[(cx-hx,cy-hy,cz-hz),(cx+hx,cy-hy,cz-hz),(cx+hx,cy+hy,cz-hz),(cx-hx,cy+hy,cz-hz),
           (cx-hx,cy-hy,cz+hz),(cx+hx,cy-hy,cz+hz),(cx+hx,cy+hy,cz+hz),(cx-hx,cy+hy,cz+hz)]
        f=[(1,2,3,4),(5,8,7,6),(1,5,6,2),(2,6,7,3),(3,7,8,4),(4,8,5,1)]
        return v,f
    obj=["# "+name,"mtllib avatar.mtl",""]; mtl=["# Materials",""]; mats=set(); vo=1
    for pn,cid,cx,cy,cz,pw,ph,pd in p:
        r,g,b=bc(cid); mat=f"m{cid}"
        if mat not in mats:
            mats.add(mat); mtl+=[f"newmtl {mat}",f"Kd {r:.4f} {g:.4f} {b:.4f}",""]
        verts,faces=box(cx,cy,cz,pw,ph,pd)
        obj+=[f"o {pn}",f"usemtl {mat}"]
        for vx,vy,vz in verts: obj.append(f"v {vx:.5f} {vy:.5f} {vz:.5f}")
        for face in faces: obj.append("f "+" ".join(str(vo+i-1) for i in face))
        obj.append(""); vo+=len(verts)
    return "\n".join(obj),"\n".join(mtl)

# ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return jsonify({"status":"ok","cookie_set":bool(COOKIE),"maintenance":get_maintenance_state()})


# ── ROBLOX OAUTH 2.0 ROUTES ────────────────────────────────────────────

@app.get("/auth/roblox")
def auth_roblox():
    """Redirect to Roblox OAuth consent screen."""
    # Generate state and store in signed short-lived cookie (5 min)
    state = secrets.token_urlsafe(16)
    resp = make_response(redirect(
        f"{ROBLOX_AUTH_URL}?{urlencode({'client_id': ROBLOX_CLIENT_ID, 'redirect_uri': ROBLOX_REDIRECT_URI, 'response_type': 'code', 'scope': ROBLOX_SCOPES, 'state': state})}"
    ))
    resp.set_cookie("oauth_state", state, httponly=True, secure=True, samesite="Lax", max_age=300)
    return resp


@app.get("/auth/roblox/callback")
def auth_roblox_callback():
    """Handle Roblox OAuth callback, exchange code for token, create session."""
    code = request.args.get("code")
    state = request.args.get("state")
    error = request.args.get("error")

    # Verify state from cookie (CSRF protection)
    cookie_state = request.cookies.get("oauth_state")
    if not cookie_state or not secrets.compare_digest(state or "", cookie_state):
        resp = make_response(render_template_string(
            "<h1>Invalid OAuth state</h1><p>The authorization request expired or was tampered with. <a href='/auth/roblox'>Try again</a>.</p>"
        ), 400)
        resp.set_cookie("oauth_state", "", expires=0)
        return resp

    if error:
        return render_template_string(
            "<h1>OAuth error</h1><p>Roblox denied the request.</p>"
        ), 400

    if not code:
        return render_template_string(
            "<h1>Missing authorization code</h1><p>The callback did not include an authorization code. <a href='/auth/roblox'>Try again</a>.</p>"
        ), 400

    try:
        # Exchange code for access token
        token_data = {
            "client_id": ROBLOX_CLIENT_ID,
            "client_secret": ROBLOX_CLIENT_SECRET,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": ROBLOX_REDIRECT_URI
        }
        token_resp = requests.post(ROBLOX_TOKEN_URL, data=token_data, timeout=15)
        token_resp.raise_for_status()
        token_json = token_resp.json()

        access_token = token_json.get("access_token")
        # refresh_token intentionally not stored

        # Get user info
        user_resp = requests.get(
            ROBLOX_USER_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15
        )
        user_resp.raise_for_status()
        user_json = user_resp.json()

        # Store user data in Flask signed cookie session (no access/refresh tokens)
        session.permanent = True
        session["user"] = {
            "user_id": str(user_json.get("sub") or user_json.get("id")),
            "username": user_json.get("preferred_username") or user_json.get("username"),
            "display_name": user_json.get("name"),
            "avatar_url": user_json.get("picture"),
            "expiry": time.time() + 3600  # 1 hour
        }

        # Clear state cookie
        resp = make_response(redirect("/?auth=success"))
        resp.set_cookie("oauth_state", "", expires=0)
        return resp

    except requests.RequestException as e:
        print(f"[OAUTH] Token/userinfo request failed: {e}")
        return render_template_string(
            "<h1>Authentication failed</h1><p>Could not complete sign-in. <a href='/auth/roblox'>Try again</a>.</p>"
        ), 502


@app.get("/auth/me")
def auth_me():
    """Get current user info from session."""
    user = session.get("user")
    if user and user.get("expiry", 0) > time.time():
        return jsonify({
            "authenticated": True,
            "via": "session",
            "user_id": user["user_id"],
            "username": user["username"],
            "display_name": user.get("display_name"),
            "avatar_url": user.get("avatar_url")
        })
    return jsonify({"authenticated": False})


@app.post("/auth/logout")
def auth_logout():
    """Logout and clear session."""
    session.clear()
    return jsonify({"success": True})


def get_current_user_id():
    """Get user_id from session. Returns (user_id, error)."""
    user = session.get("user")
    if user and user.get("expiry", 0) > time.time():
        return user["user_id"], None
    return None, "Authentication required"


# ── API KEY HELPERS ──────────────────────────────────────────────────

def generate_api_key() -> tuple[str, str]:
    """Returns (full_key, key_prefix). Full key shown once; prefix stored for display."""
    # key_prefix = first 8 chars of token_urlsafe(32) for display
    # Full key = rbx3d_<32-char token>
    token = secrets.token_urlsafe(API_KEY_RANDOM_BYTES)  # 43 chars (32 bytes base64url)
    prefix = token[:API_KEY_PREFIX_LEN]  # first 8 chars for display
    full_key = f"{API_KEY_PREFIX}_{token}"
    return full_key, prefix


def hash_api_key(key: str) -> str:
    """SHA-256 hex hash for storage (64 hex chars)."""
    return hashlib.sha256(key.encode()).hexdigest()


def verify_api_key(key: str, key_hash: str) -> bool:
    """Constant-time verify using hmac.compare_digest."""
    computed_hash = hashlib.sha256(key.encode()).hexdigest()
    return hmac.compare_digest(computed_hash, key_hash)


def check_api_key_rate_limit(key_id: str, rpm: int, rph: int):
    """Returns (response, status) if over limit, else None."""
    now = time.time()
    minute_key = f"{key_id}:m:{int(now // 60)}"
    hour_key = f"{key_id}:h:{int(now // 3600)}"

    for bucket_key, limit, window in [
        (minute_key, rpm, 60),
        (hour_key, rph, 3600)
    ]:
        bucket = _api_key_rate_buckets.setdefault(bucket_key, 0)
        if bucket >= limit:
            retry_after = int(window - (now % window)) + 1
            return jsonify({
                "error": "Rate limit exceeded",
                "retry_after": retry_after,
                "limit": limit,
                "window_seconds": window
            }), 429
        _api_key_rate_buckets[bucket_key] = bucket + 1

    return None


def require_api_key(required_scopes: list[str] = None):
    """
    Decorator for routes that accept API key authentication.
    Checks Authorization: Bearer <key> header.
    Validates: exists, not expired, not revoked, scopes match, rate limit OK.
    Sets g.api_key_user_id, g.api_key_scopes, g.api_key_id for the route.
    """
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not API_KEY_SUPABASE:
                return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401

            provided_key = auth[7:].strip()
            if not provided_key.startswith(f"{API_KEY_PREFIX}_"):
                return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401

            # Compute hash for lookup
            key_hash = hash_api_key(provided_key)

            # Fetch candidate by hash (unique index)
            try:
                resp = API_KEY_SUPABASE.table("api_keys") \
                    .select("*") \
                    .eq("key_hash", key_hash) \
                    .is_("revoked_at", "null") \
                    .gt("expires_at", datetime.utcnow().isoformat()) \
                    .execute()
            except Exception:
                return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

            if not resp.data:
                return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401

            key_row = resp.data[0]

            # Verify hash (constant-time)
            if not verify_api_key(provided_key, key_row["key_hash"]):
                return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401

            # Validate key_id from DB before using in subsequent queries
            key_id = key_row["id"]
            if not _validate_key_id(key_id):
                return jsonify({"error": "Invalid key record"}), 500

            # Scope check
            key_scopes = set(key_row["scopes"] or [])
            if required_scopes and not set(required_scopes).issubset(key_scopes):
                return jsonify({
                    "error": "Insufficient scopes",
                    "required": required_scopes,
                    "have": list(key_scopes)
                }), 403

            # Rate limiting (per-key, sliding window)
            rl_resp = check_api_key_rate_limit(key_id, key_row["rate_limit_rpm"], key_row["rate_limit_rph"])
            if rl_resp:
                return rl_resp

            # Update last_used_at (async, best-effort) - validate key_id again
            if _validate_key_id(key_id):
                try:
                    API_KEY_SUPABASE.table("api_keys").update({"last_used_at": datetime.utcnow().isoformat()}).eq("id", key_id).execute()
                except Exception:
                    pass  # best-effort

            # Attach to request context
            g.api_key_user_id = key_row["user_id"]
            g.api_key_scopes = key_scopes
            g.api_key_id = key_row["id"]
            g.auth_via = "api_key"

            return f(*args, **kwargs)
        return wrapped
    return decorator


def dual_auth(required_scopes=None):
    """Allows either session auth (existing) or API key auth."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            # Try session first
            user_id, err = get_current_user_id()
            if not err:
                g.auth_via = "session"
                g.user_id = user_id
                return f(*args, **kwargs)

            # Try API key - only check API key service if a key is actually presented
            auth = request.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                provided_key = auth[7:].strip()
                if provided_key.startswith(f"{API_KEY_PREFIX}_"):
                    if not API_KEY_SUPABASE:
                        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

                    # Compute hash for lookup
                    key_hash = hash_api_key(provided_key)

                    try:
                        resp = API_KEY_SUPABASE.table("api_keys") \
                            .select("*") \
                            .eq("key_hash", key_hash) \
                            .is_("revoked_at", "null") \
                            .gt("expires_at", datetime.utcnow().isoformat()) \
                            .execute()
                    except Exception:
                        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

                    if resp.data:
                        key_row = resp.data[0]
                        if verify_api_key(provided_key, key_row["key_hash"]):
                            key_scopes = set(key_row["scopes"] or [])
                            if required_scopes is None or set(required_scopes).issubset(key_scopes):
                                key_id = key_row["id"]
                                if not _validate_key_id(key_id):
                                    return jsonify({"error": "Invalid key record"}), 500
                                rl_resp = check_api_key_rate_limit(key_id, key_row["rate_limit_rpm"], key_row["rate_limit_rph"])
                                if not rl_resp:
                                    if _validate_key_id(key_id):
                                        try:
                                            API_KEY_SUPABASE.table("api_keys").update({"last_used_at": datetime.utcnow().isoformat()}).eq("id", key_id).execute()
                                        except Exception:
                                            pass  # best-effort
                                    g.api_key_user_id = key_row["user_id"]
                                    g.api_key_scopes = key_scopes
                                    g.api_key_id = key_id
                                    g.auth_via = "api_key"
                                    return f(*args, **kwargs)
                                return rl_resp
                            return jsonify({
                                "error": "Insufficient scopes",
                                "required": required_scopes,
                                "have": list(key_scopes)
                            }), 403
                        return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401
                    return jsonify({"error": "Invalid credentials", "error_code": "invalid_credentials"}), 401

            return jsonify({"error": "Authentication required", "error_code": "auth_required"}), 401
        return wrapped
    return decorator


def require_session():
    """Decorator that ONLY accepts session authentication (no API keys).
    Used for key management routes which must not be accessible via API keys."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            user_id, err = get_current_user_id()
            if not err:
                g.auth_via = "session"
                g.user_id = user_id
                return f(*args, **kwargs)
            return jsonify({"error": "Authentication required", "error_code": "auth_required"}), 401
        return wrapped
    return decorator


# ── API KEY MANAGEMENT ────────────────────────────────────────────────

@app.post("/api/admin/keys")
@require_session()
def create_api_key():
    """
    Body: { "name": "My bot", "scopes": ["catalog"], "expires_at": "2026-12-31T23:59:59Z", "rate_limit_rpm": 60, "rate_limit_rph": 1000 }
    Returns: { "key": "rbx3d_<token>", "key_id": "uuid", "prefix": "<8-char>", "expires_at": "...", "scopes": [...] }
    Key shown ONCE — never returned again.
    Max 5 active keys per user.
    """
    user_id, err = get_current_user_id()
    if err:
        return jsonify({"error": err}), 401

    data = request.get_json() or {}
    name = (data.get("name") or "").strip()
    scopes = data.get("scopes") or []
    expires_at = data.get("expires_at")
    rpm = int(data.get("rate_limit_rpm", 60))
    rph = int(data.get("rate_limit_rph", 1000))

    # Validation
    if not name:
        return jsonify({"error": "name required"}), 400
    if len(name) > 100:
        return jsonify({"error": "name too long (max 100)"}), 400
    # Use module-level _VALID_SCOPES (catalog, avatar only - no admin)
    if not scopes or not set(scopes).issubset(_VALID_SCOPES):
        return jsonify({"error": f"scopes must be non-empty subset of {list(_VALID_SCOPES)}"}), 400
    try:
        exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if exp_dt <= now:
            return jsonify({"error": "expires_at must be in the future"}), 400
        # Cap max expiry (1 year) - also enforced by DB CHECK constraint
        if exp_dt > now + timedelta(days=365):
            return jsonify({"error": "expires_at too far in future (max 365 days)"}), 400
    except Exception:
        return jsonify({"error": "expires_at must be valid ISO 8601 UTC (e.g. 2026-12-31T23:59:59Z)"}), 400
    if rpm < 1 or rpm > 300:
        return jsonify({"error": "rate_limit_rpm must be 1-300"}), 400
    if rph < 1 or rph > 10000:
        return jsonify({"error": "rate_limit_rph must be 1-10000"}), 400

    # Check max 5 active keys per user
    try:
        active_count = API_KEY_SUPABASE.table("api_keys") \
            .select("id", count="exact") \
            .eq("user_id", user_id) \
            .is_("revoked_at", "null") \
            .gt("expires_at", datetime.utcnow().isoformat()) \
            .execute()
        if active_count.count is not None and active_count.count >= 5:
            return jsonify({"error": "Maximum 5 active keys per user", "error_code": "too_many_keys"}), 409
    except Exception:
        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

    # Generate key
    full_key, prefix = generate_api_key()
    # Validate prefix before Supabase request
    if not _validate_key_prefix(prefix):
        return jsonify({"error": "Invalid key format"}), 500

    # Validate user_id before Supabase insert
    if not _validate_user_id(user_id):
        return jsonify({"error": "Invalid user"}), 401
    if not _validate_scopes(scopes):
        return jsonify({"error": "Invalid scopes"}), 400

    key_hash = hash_api_key(full_key)

    try:
        insert_resp = API_KEY_SUPABASE.table("api_keys").insert({
            "user_id": user_id,
            "key_hash": key_hash,
            "key_prefix": prefix,
            "name": name,
            "scopes": scopes,
            "expires_at": exp_dt.isoformat(),
            "rate_limit_rpm": rpm,
            "rate_limit_rph": rph,
        }).execute()
    except Exception:
        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

    if not insert_resp.data:
        return jsonify({"error": "Failed to create key"}), 500

    key_row = insert_resp.data[0]
    return jsonify({
        "key": full_key,                    # ONLY TIME THIS IS RETURNED
        "key_id": key_row["id"],
        "prefix": prefix,
        "name": name,
        "scopes": scopes,
        "expires_at": key_row["expires_at"],
        "rate_limit_rpm": rpm,
        "rate_limit_rph": rph,
        "created_at": key_row["created_at"],
        "warning": "Store this key securely. It will not be shown again."
    }), 201


@app.get("/api/admin/keys")
@require_session()
def list_api_keys():
    """List current user's keys (no secrets)."""
    user_id, err = get_current_user_id()
    if err:
        return jsonify({"error": err}), 401

    if not _validate_user_id(user_id):
        return jsonify({"error": "Invalid user"}), 401

    try:
        resp = API_KEY_SUPABASE.table("api_keys") \
            .select("id,key_prefix,name,scopes,expires_at,created_at,revoked_at,last_used_at,rate_limit_rpm,rate_limit_rph") \
            .eq("user_id", user_id) \
            .order("created_at", desc=True) \
            .execute()
    except Exception:
        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

    return jsonify({"keys": resp.data or []})


@app.delete("/api/admin/keys/<key_id>")
@require_session()
def revoke_api_key(key_id):
    """Revoke (soft delete) a key."""
    user_id, err = get_current_user_id()
    if err:
        return jsonify({"error": err}), 401

    if not _validate_user_id(user_id):
        return jsonify({"error": "Invalid user"}), 401
    if not _validate_key_id(key_id):
        return jsonify({"error": "Invalid key ID"}), 400

    # Verify ownership
    try:
        check = API_KEY_SUPABASE.table("api_keys").select("id").eq("id", key_id).eq("user_id", user_id).execute()
    except Exception:
        return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503

    if not check.data:
        return jsonify({"error": "Key not found"}), 404

    if _validate_key_id(key_id):
        try:
            API_KEY_SUPABASE.table("api_keys").update({"revoked_at": datetime.utcnow().isoformat()}).eq("id", key_id).execute()
        except Exception:
            return jsonify({"error": "Authentication service unavailable", "error_code": "api_keys_unavailable"}), 503
    return jsonify({"success": True, "revoked_at": datetime.utcnow().isoformat()})


@app.get("/api/audio/ping")
def audio_ping():
    return jsonify({"status":"audio ok"})
@app.get("/api/avatar/info")
def avatar_info():
    user=request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    try:
        cached=cache_get(f"info_{user}")
        if cached: return jsonify(cached)
        uid=resolve(user)
        info=rget(f"https://users.roblox.com/v1/users/{uid}")
        av=rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
        th=rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")
        result={"userId":uid,"username":info.get("name"),"displayName":info.get("displayName"),
            "created":info.get("created"),"rigType":av.get("playerAvatarType"),
            "scales":av.get("scales"),"bodyColors":av.get("bodyColors"),
            "assets":av.get("assets",[]),
            "thumbnailUrl":(th.get("data") or [{}])[0].get("imageUrl"),
            "profileUrl":f"https://www.roblox.com/users/{uid}/profile"}
        cache_set(f"info_{user}",result)
        return jsonify(result)
    except Exception as e: return safe_error(e)

@app.get("/api/avatar/wearing")
def avatar_wearing():
    """List the catalog items (Shirts, Pants, Accessories, MeshParts, etc.) a user
    currently has equipped -- built for Packed Catalog so the frontend can add every
    one of them to the pack in one shot instead of the user typing IDs by hand.
    Body scale/colors aren't catalog items and are left out; only real wearable
    assets with an id are returned."""
    user=request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    try:
        cache_key = f"wearing_{user}"
        cached = cache_get(cache_key)
        if cached: return jsonify(cached)

        uid=resolve(user)
        info=rget(f"https://users.roblox.com/v1/users/{uid}")
        av=rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
        th=rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")

        items = []
        for a in av.get("assets", []):
            aid = a.get("id")
            if not aid: continue
            atype = a.get("assetType") or {}
            items.append({
                "id": aid,
                "name": a.get("name") or f"Asset {aid}",
                "assetTypeId": atype.get("id"),
                "assetTypeName": atype.get("name"),
            })
        if not items:
            return jsonify({"error": f"'{user}' tidak sedang memakai item apa pun (avatar kosong/default)."}), 404

        result = {
            "userId": uid,
            "username": info.get("name"),
            "displayName": info.get("displayName"),
            "thumbnailUrl": (th.get("data") or [{}])[0].get("imageUrl"),
            "items": items,
        }
        cache_set(cache_key, result)
        return jsonify(result)
    except Exception as e: return safe_error(e)

@app.get("/api/avatar/3d-urls")
def avatar_3d_urls():
    user=request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    try:
        uid=resolve(user)
        url=get_3d_manifest(uid)
        if not url: return jsonify({"error":"3D thumbnail tidak tersedia","hints":["Coba lagi dalam 30 detik","Avatar mungkin R6"]}),503
        m=rget(url)
        return jsonify({"userId":uid,"objUrl":m.get("obj"),"mtlUrl":m.get("mtl"),"textures":m.get("textures",[])})
    except Exception as e: return safe_error(e)

def fix_url(url):
    if url and not url.startswith("http"):
        return f"https://t2.rbxcdn.com/{url}"
    return url

@app.get("/api/avatar/download-full")
def avatar_download_full():
    user=request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    rl = check_rate_limit("avatar-download", limit=15, window_s=60)
    if rl: return rl
    try:
        uid=resolve(user)
        info=rget(f"https://users.roblox.com/v1/users/{uid}")
        name=info.get("name",str(uid))
        manifest_url=get_3d_manifest(uid)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            if manifest_url:
                m=rget(manifest_url)
                if m.get("obj"): zf.writestr(f"{name}.obj",rget_cdn(fix_url(m["obj"])))
                if m.get("mtl"): zf.writestr(f"{name}.mtl",rget_cdn(fix_url(m["mtl"])))
                for i,tx in enumerate(m.get("textures",[])):
                    try: zf.writestr(f"textures/texture_{i}.png",rget_cdn(fix_url(tx)))
                    except: pass
                zf.writestr("README.txt",f"Avatar: {name}\nImport {name}.obj\nTextures ada di folder textures/\nDi Prisma 3D: Import OBJ -> Material -> load texture\nDi Nomad Sculpt: Import -> OBJ -> Material -> Base Color -> pilih texture")
            else:
                av=rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
                obj_t,mtl_t=procedural(av,name)
                zf.writestr(f"{name}.obj",obj_t)
                zf.writestr(f"{name}.mtl",mtl_t)
                try:
                    th=rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")
                    tu=(th.get("data") or [{}])[0].get("imageUrl")
                    if tu: zf.writestr(f"textures/{name}_preview.png",rget_bytes(tu))
                except: pass
                zf.writestr("README.txt",f"Avatar: {name} (Procedural)\nOBJ: geometry dengan warna dasar\nTextures: preview thumbnail di textures/\nDi Prisma 3D: Import OBJ -> Material -> load texture\nDi Nomad Sculpt: Import -> OBJ")
        buf.seek(0)
        return Response(buf.read(),mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{name}_full.zip")})
    except Exception as e: return safe_error(e)

@app.get("/api/avatar/procedural-download")
def avatar_procedural_download():
    user=request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    rig_arg=(request.args.get("rig","auto") or "auto").lower()
    if rig_arg not in ("auto","r6","r15"):
        return jsonify({"error":"rig harus auto, r6, atau r15"}),400
    rl = check_rate_limit("avatar-download", limit=15, window_s=60)
    if rl: return rl
    try:
        uid=resolve(user)
        av=rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
        info=rget(f"https://users.roblox.com/v1/users/{uid}")
        name=info.get("name",str(uid))
        own_rig=av.get("playerAvatarType","R6")
        rig=own_rig if rig_arg=="auto" else rig_arg.upper()
        obj_t,mtl_t=procedural(av,name,rig)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{name}.obj",obj_t)
            zf.writestr(f"{name}.mtl",mtl_t)
            zf.writestr("README.txt",
                f"Avatar: {name}\nOriginal rig: {own_rig}\nExported as: {rig}"
                f"{' (converted)' if rig!=own_rig else ''}\n\n"
                "Block model built from the avatar's body colors and scales.\n"
                "It is NOT the avatar's real mesh: clothing and accessories are not included.\n")
            try:
                th=rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")
                tu=(th.get("data") or [{}])[0].get("imageUrl")
                if tu: zf.writestr(f"textures/{name}_preview.png",rget_bytes(tu))
            except: pass
        buf.seek(0)
        return Response(buf.read(),mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{name}_procedural_{rig}.zip")})
    except Exception as e: return safe_error(e)

_ANIMATION_ASSET_TYPE_IDS = {24, 61}  # 24=Animation (classic), 61=EmoteAnimation
_ANIMATION_ASSET_TYPE_NAMES = {"animation", "emoteanimation"}

def _is_animation_asset_type(atype):
    """atype can come back as an int, a numeric string, or a name string
    depending on which of catalog_info()'s 3 fallback endpoints answered."""
    if atype is None:
        return False
    if isinstance(atype, int) or (isinstance(atype, str) and atype.strip().isdigit()):
        return int(atype) in _ANIMATION_ASSET_TYPE_IDS
    if isinstance(atype, str):
        return atype.strip().lower().replace(" ", "") in _ANIMATION_ASSET_TYPE_NAMES
    return False


@app.get("/api/catalog/info")
def catalog_info():
    aid = request.args.get("asset_id","")
    if not aid: return jsonify({"error":"asset_id required"}),400
    try:
        aid_int = int(aid)
    except ValueError:
        return jsonify({"error":"asset_id harus berupa angka"}),400

    cache_key = f"catinfo_{aid_int}"
    cached = cache_get(cache_key)
    if cached: return jsonify(cached)

    try:
        s   = get_scraper()
        item = {}

        # Coba 3 endpoint berbeda
        endpoints = [
            f"https://catalog.roblox.com/v1/catalog/items/{aid_int}/details?itemType=Asset",
            f"https://economy.roblox.com/v2/assets/{aid_int}/details",
            f"https://apis.roblox.com/assets/v1/assets/{aid_int}",
        ]
        for ep in endpoints:
            try:
                # Open Cloud (apis.roblox.com) needs x-api-key — the cookie-based
                # cloudscraper session alone isn't accepted for this one per Roblox's spec.
                extra_headers = oc_headers() if "apis.roblox.com" in ep else {}
                r = s.get(ep, headers=extra_headers, timeout=10)
                if r.status_code == 200:
                    item = r.json(); break
            except: continue

        # Fallback POST
        if not item:
            try:
                d = rpost("https://catalog.roblox.com/v1/catalog/items/details",
                          {"items":[{"itemType":"Asset","id":aid_int}]})
                item = (d.get("data") or [{}])[0]
            except: pass

        if not item:
            # Bukan Asset — coba sebagai Bundle
            bundle = _resolve_bundle(aid_int, s)
            if bundle:
                thumb = _bundle_thumbnail(aid_int, s)
                result = {
                    "assetId": aid_int,
                    "isBundle": True,
                    "isAnimationBundle": bundle.get("isAnimationBundle", False),
                    "name": bundle["name"],
                    "assetType": "Animation Bundle" if bundle.get("isAnimationBundle") else "Bundle",
                    "assetTypeId": None,
                    "creatorName": bundle.get("creatorName",""),
                    "price": bundle.get("price"),
                    "thumbnailUrl": thumb,
                    "catalogUrl": f"https://www.roblox.com/bundles/{aid_int}",
                    "bundleItemCount": len(bundle["asset_ids"]),
                }
                cache_set(cache_key, result)
                return jsonify(result)

            # Bukan Bundle juga — coba anggap sebagai aset gambar datar (mis. Avatar
            # Background) yang belum/tidak dikenali endpoint metadata klasik di atas.
            # Kalau thumbnail-nya ada, item ini nyata — tawarkan sebagai download PNG.
            try:
                th2    = s.get(f"https://thumbnails.roblox.com/v1/assets?assetIds={aid_int}&size=420x420&format=Png",timeout=10).json()
                thumb2 = (th2.get("data") or [{}])[0].get("imageUrl")
            except: thumb2 = None
            if thumb2:
                name2 = _resolve_item_name(aid_int, s) or f"Asset {aid_int}"
                result = {
                    "assetId": aid_int,
                    "isBackground": True,
                    "name": name2,
                    "assetType": "Profile Background",
                    "assetTypeId": ASSET_TYPE_AVATAR_BACKGROUND,
                    "creatorName": "",
                    "price": None,
                    "thumbnailUrl": thumb2,
                    "catalogUrl": f"https://www.roblox.com/catalog/{aid_int}",
                }
                cache_set(cache_key, result)
                return jsonify(result)
            return jsonify({"error":f"Asset {aid} tidak ditemukan atau tidak dapat diakses"}),404

        # Thumbnail
        try:
            th    = s.get(f"https://thumbnails.roblox.com/v1/assets?assetIds={aid}&size=420x420&format=Png",timeout=10).json()
            thumb = (th.get("data") or [{}])[0].get("imageUrl")
        except: thumb = None

        name    = item.get("name") or item.get("displayName") or f"Asset {aid}"
        creator = item.get("creatorName") or item.get("creator",{}).get("name","")
        price   = item.get("price") or item.get("priceInRobux")
        atype   = item.get("assetType") or item.get("assetTypeId")
        is_bg   = _is_background_item(item)
        is_anim = _is_animation_asset_type(atype)

        result = {"assetId":aid_int,"name":name,
            "assetType":"Animation" if is_anim else ("Profile Background" if is_bg else atype),
            "isBackground": is_bg,
            "isAnimationBundle": is_anim,
            "creatorName":creator,"price":price,
            "thumbnailUrl":thumb,"catalogUrl":f"https://www.roblox.com/catalog/{aid}"}
        cache_set(cache_key, result)
        return jsonify(result)
    except Exception as e: return safe_error(e)

# ── CATALOG BROWSE (marketplace preview) ────────────────────────────
# Lets users search/browse the Roblox catalog from inside 3DRBXMT instead of
# hunting for an asset ID on roblox.com first. Read-only, public data only,
# and every card it returns feeds straight into the existing /api/catalog/info
# + download flow by asset ID.
#
# HOW FILTERING WORKS (and why it's built this way):
# Roblox's own Category/Subcategory enum values are the part of its search API
# that changes most and that we can't verify offline. So the *source of truth*
# for a filter is each result's real assetType/bundleType, checked here. The
# Roblox "Category" is only a hint to narrow the upstream search. If Roblox
# rejects the hint (HTTP 400) or it yields nothing, we retry without it and
# page through the unfiltered results instead -- slower, but still correct.
# If a category misbehaves, fix its row in _BROWSE_TAXONOMY below.
_BROWSE_SORTS = {          # our key -> Roblox SortType
    "relevance":  0,
    "favorited":  1,
    "bestseller": 2,
    "newest":     3,
    "priceasc":   4,
    "pricedesc":  5,
}
# Roblox numeric AssetType -> readable label.
_BROWSE_ASSET_TYPE_NAMES = {
    2: "T-Shirt", 8: "Hat", 11: "Shirt", 12: "Pants", 17: "Head", 18: "Face",
    19: "Gear", 24: "Animation", 27: "Torso", 28: "Right Arm", 29: "Left Arm",
    30: "Left Leg", 31: "Right Leg", 41: "Hair", 42: "Face Accessory",
    43: "Neck", 44: "Shoulder", 45: "Front", 46: "Back", 47: "Waist",
    61: "Emote", 64: "T-Shirt (Layered)", 65: "Shirt (Layered)",
    66: "Pants (Layered)", 67: "Jacket", 68: "Sweater", 69: "Shorts",
    70: "Left Shoe", 71: "Right Shoe", 72: "Dress/Skirt", 76: "Eyebrow",
    77: "Eyelash", 78: "Mood", 79: "Dynamic Head", 92: "Background",
}
# Some Roblox responses give the type as a name instead of a number.
_BROWSE_ASSET_TYPE_BY_NAME = {
    "tshirt": 2, "hat": 8, "shirt": 11, "pants": 12, "head": 17, "face": 18,
    "gear": 19, "animation": 24, "hairaccessory": 41, "faceaccessory": 42,
    "neckaccessory": 43, "shoulderaccessory": 44, "frontaccessory": 45,
    "backaccessory": 46, "waistaccessory": 47, "emoteanimation": 61,
    "tshirtaccessory": 64, "shirtaccessory": 65, "pantsaccessory": 66,
    "jacketaccessory": 67, "sweateraccessory": 68, "shortsaccessory": 69,
    "leftshoeaccessory": 70, "rightshoeaccessory": 71,
    "dressskirtaccessory": 72, "dynamichead": 79,
}
_BROWSE_BUNDLE_TYPES = {1: "BodyParts", 2: "AvatarAnimations"}

# group -> {"roblox": Category hint, "subs": {key: filter}}
# Sub filter keys: asset_types (set of ints) | bundle_types (set of names) |
# hint (extra keyword, for types that have no reliable asset-type ID) |
# roblox (overrides the group's Category hint for this sub).
_BROWSE_TAXONOMY = {
    "body": {"roblox": "BodyParts", "subs": {
        "fullbodies": {"bundle_types": {"BodyParts"}},
        "hair":       {"asset_types": {41}, "roblox": "Accessories"},
        "heads":      {"asset_types": {17, 79}},
    }},
    "clothing": {"roblox": "Clothing", "subs": {
        "shirts":        {"asset_types": {65}},
        "tshirts":       {"asset_types": {64}},
        "sweaters":      {"asset_types": {68}},
        "jackets":       {"asset_types": {67}},
        "pants":         {"asset_types": {66}},
        "dresses":       {"asset_types": {72}},
        "bodysuits":     {"hint": "bodysuit"},
        "shorts":        {"asset_types": {69}},
        "shoes":         {"asset_types": {70, 71}},
        # Classic clothing isn't returned by Roblox's plain Category=Clothing
        # search. "variants" are candidate upstream searches tried in order, each
        # probed with one page and accepted only if it yields items of the
        # right real type; "hint" is a last-resort keyword used only when no
        # variant works. Wrong guesses are harmless (they match nothing).
        "classicshirts":   {"asset_types": {11}, "hint": "shirt", "hint_n_only": True,
                            "variants": [{"Category": "Clothing", "Subcategory": "ClassicShirts"},
                                         {"Category": "Clothing", "Subcategory": "Shirts"},
                                         {"AssetTypes": "11"}]},
        "classictshirts":  {"asset_types": {2},  "hint": "t-shirt", "hint_n_only": True,
                            "variants": [{"Category": "Clothing", "Subcategory": "ClassicTShirts"},
                                         {"Category": "Clothing", "Subcategory": "TShirts"},
                                         {"AssetTypes": "2"}]},
        "classicpants":    {"asset_types": {12}, "hint": "pants", "hint_n_only": True,
                            "variants": [{"Category": "Clothing", "Subcategory": "ClassicPants"},
                                         {"Category": "Clothing", "Subcategory": "Pants"},
                                         {"AssetTypes": "12"}]},
    }},
    "accessories": {"roblox": "Accessories", "subs": {
        "head":     {"asset_types": {8}},
        "face":     {"asset_types": {42}},
        "neck":     {"asset_types": {43}},
        "shoulder": {"asset_types": {44}},
        "front":    {"asset_types": {45}},
        "back":     {"asset_types": {46}},
        "waist":    {"asset_types": {47}},
        "gear":     {"asset_types": {19}, "roblox": "Gear"},
    }},
    "backgrounds": {"roblox": None, "subs": {}, "asset_types": {92}, "hint": "background"},
    "animations": {"roblox": "AvatarAnimations", "subs": {
        "bundles": {"bundle_types": {"AvatarAnimations"}},
        "emotes":  {"asset_types": {61}},
    }},
}
# Older clients sent flat category keys; keep them working.
_BROWSE_LEGACY = {"bodyparts": ("body", ""), "gear": ("accessories", "gear")}

_BROWSE_LIMIT      = 30     # items per upstream Roblox page
_BROWSE_WANT       = 24     # stop paging once we have at least this many matches
_BROWSE_MAX_PAGES  = 4      # upstream pages per request (bounds latency)
_BROWSE_BUDGET_S   = 7      # wall-clock budget for one browse request: Vercel's default
                            # function limit is 10s (Hobby), so stop searching well before it
_RBXCDN_RE = re.compile(r"^https://[a-z0-9\-]+\.rbxcdn\.com/")

def _browse_asset_type(v):
    if isinstance(v, int): return v
    if isinstance(v, str):
        if v.strip().isdigit(): return int(v)
        return _BROWSE_ASSET_TYPE_BY_NAME.get(v.strip().lower().replace(" ", "").replace("-", ""))
    return None

def _browse_bundle_type(v):
    if isinstance(v, int): return _BROWSE_BUNDLE_TYPES.get(v)
    if isinstance(v, str): return v
    return None

def _browse_filter_for(group, sub):
    """-> dict with asset_types|None, bundle_types|None, hint|None, hint_n_only, variants."""
    g = _BROWSE_TAXONOMY[group]
    if sub:
        f = g["subs"][sub]
        return {"asset_types": f.get("asset_types"), "bundle_types": f.get("bundle_types"),
                "hint": f.get("hint"), "hint_n_only": f.get("hint_n_only", False),
                "variants": f.get("variants", [])}
    if "asset_types" in g:                      # leaf group with its own types
        return {"asset_types": g["asset_types"], "bundle_types": None,
                "hint": g.get("hint"), "hint_n_only": False, "variants": []}
    a, b = set(), set()                         # group-level = union of its subs
    for f in g["subs"].values():
        a |= f.get("asset_types", set()); b |= f.get("bundle_types", set())
    return {"asset_types": a or None, "bundle_types": b or None,
            "hint": None, "hint_n_only": False, "variants": []}

def _browse_match(item, asset_types, bundle_types):
    if not asset_types and not bundle_types: return True
    if item.get("itemType", "Asset") == "Bundle":
        return bool(bundle_types) and _browse_bundle_type(item.get("bundleType")) in bundle_types
    return bool(asset_types) and _browse_asset_type(item.get("assetType")) in asset_types

def _browse_thumbs(s, asset_ids, bundle_ids):
    """Batch-fetch small thumbnails. Never raises: a missing thumbnail must not
    take the whole result list down with it."""
    out = {}
    try:
        if asset_ids:
            r = s.get("https://thumbnails.roblox.com/v1/assets",
                      params={"assetIds": ",".join(map(str, asset_ids)),
                              "size": "150x150", "format": "Png"}, timeout=6)
            if r.status_code == 200:
                for d in r.json().get("data", []):
                    if d.get("imageUrl") and _RBXCDN_RE.match(d["imageUrl"]):
                        out[("Asset", d.get("targetId"))] = d["imageUrl"]
    except Exception as e:
        print(f"[browse] asset thumbs failed: {type(e).__name__}: {e}")
    try:
        if bundle_ids:
            r = s.get("https://thumbnails.roblox.com/v1/bundles/thumbnails",
                      params={"bundleIds": ",".join(map(str, bundle_ids)),
                              "size": "150x150", "format": "Png"}, timeout=6)
            if r.status_code == 200:
                for d in r.json().get("data", []):
                    if d.get("imageUrl") and _RBXCDN_RE.match(d["imageUrl"]):
                        out[("Bundle", d.get("targetId"))] = d["imageUrl"]
    except Exception as e:
        print(f"[browse] bundle thumbs failed: {type(e).__name__}: {e}")
    return out

def _rbx_batch_details(s, refs):
    """POST catalog/v1/catalog/items/details with Roblox's CSRF handshake: the first
    POST is answered 403 + an x-csrf-token header, and must be repeated with that
    token. (The plain rpost() helper skips the handshake, so it fails here.)
    Returns the list of detail dicts; raises on any other failure."""
    url = "https://catalog.roblox.com/v1/catalog/items/details"
    body = {"items": refs}
    r = s.post(url, json=body, timeout=6)
    if r.status_code == 403 and r.headers.get("x-csrf-token"):
        r = s.post(url, json=body, headers={"X-CSRF-TOKEN": r.headers["x-csrf-token"]}, timeout=6)
    if r.status_code != 200:
        raise RuntimeError(f"batch details HTTP {r.status_code}")
    return r.json().get("data") or []

def _rbx_details_each(s, order, deadline):
    """Last resort when the batch call is unavailable: ask for each item on its own
    (the same GET the rest of the app already relies on), a few at a time, and stop
    when the time budget is spent. -> {(itemType, id): details}"""
    from concurrent.futures import ThreadPoolExecutor
    def one(ref):
        t, i = ref
        if time.time() > deadline: return t, i, None
        try:
            r = s.get(f"https://catalog.roblox.com/v1/catalog/items/{i}/details",
                      params={"itemType": t}, timeout=4)
            return t, i, (r.json() if r.status_code == 200 else None)
        except Exception:
            return t, i, None
    out = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for t, i, d in ex.map(one, order):
            if d: out[(t, i)] = d
    return out

def _browse_page(s, params, allow_fallback=True):
    """One upstream page -> (items, next_cursor, status). items is None on failure
    (status then holds Roblox's HTTP code). Falls back to an IDs-only search
    plus one details POST if the details-search endpoint itself fails (skipped
    for speculative probes, where a 400 just means 'wrong parameter')."""
    r = s.get("https://catalog.roblox.com/v1/search/items/details", params=params, timeout=6)
    if r.status_code == 200:
        b = r.json()
        return (b.get("data") or []), b.get("nextPageCursor"), 200
    if r.status_code == 429:
        return None, None, 429
    print(f"[browse] details search HTTP {r.status_code} params={params} body={(r.text or '')[:200]!r}")
    if not allow_fallback:
        return None, None, r.status_code
    r2 = s.get("https://catalog.roblox.com/v1/search/items", params=params, timeout=6)
    if r2.status_code != 200:
        print(f"[browse] ids search HTTP {r2.status_code} body={(r2.text or '')[:200]!r}")
        return None, None, (429 if r2.status_code == 429 else r.status_code)
    b2 = r2.json()
    refs = [{"itemType": d.get("itemType", "Asset"), "id": d.get("id")}
            for d in (b2.get("data") or []) if d.get("id")]
    items = []
    if refs:
        items = _rbx_batch_details(s, refs)
    return items, b2.get("nextPageCursor"), 200

def _browse_collect(s, base_params, cursor, asset_types, bundle_types, deadline,
                    max_pages=_BROWSE_MAX_PAGES, allow_fallback=True, info=None):
    """Page upstream until we have enough matches. Returns
    (matches, next_cursor, status, scanned). On an upstream error, status != 200
    and `matches` holds whatever was gathered before it. `info` (a dict) is
    filled with a small diagnostic summary for ?debug=1."""
    out, cur, scanned, pages = [], cursor, 0, 0
    seen = {}
    status = 200
    while pages < max_pages and (pages == 0 or time.time() < deadline):
        params = dict(base_params)
        if cur: params["Cursor"] = cur
        items, nxt, status = _browse_page(s, params, allow_fallback)
        if items is None:
            break
        pages += 1; scanned += len(items)
        for i in items:
            k = (f"bundle:{i.get('bundleType')}" if i.get("itemType") == "Bundle"
                 else f"asset:{i.get('assetType')}")
            seen[k] = seen.get(k, 0) + 1
        out.extend(i for i in items if _browse_match(i, asset_types, bundle_types))
        cur = nxt
        if not cur or len(out) >= _BROWSE_WANT: break
    if info is not None:
        info.update({"upstreamStatus": status, "pages": pages, "scanned": scanned,
                     "matched": len(out),
                     "typesSeen": dict(sorted(seen.items(), key=lambda kv: -kv[1])[:8])})
    if status != 200 and pages == 0:
        return out, cursor, status, scanned
    if status != 200:                      # error after some pages: keep what we have
        return out, cur, 200, scanned
    return out, cur, 200, scanned

@app.get("/api/catalog/browse")
def catalog_browse():
    rl = check_rate_limit("browse", limit=30, window_s=60)
    if rl: return rl

    q      = (request.args.get("q", "") or "").strip()[:100]
    group  = (request.args.get("category", "all") or "all").lower()
    sub    = (request.args.get("sub", "") or "").lower()
    sort   = (request.args.get("sort", "relevance") or "relevance").lower()
    cursor = (request.args.get("cursor", "") or "").strip()
    debug  = request.args.get("debug", "") == "1"

    if group in _BROWSE_LEGACY: group, sub = _BROWSE_LEGACY[group]
    if group != "all" and group not in _BROWSE_TAXONOMY:
        return jsonify({"error": "category tidak valid"}), 400
    if group == "all": sub = ""
    if sub and sub not in _BROWSE_TAXONOMY[group]["subs"]:
        return jsonify({"error": "subcategory tidak valid"}), 400
    if sort not in _BROWSE_SORTS:
        return jsonify({"error": "sort tidak valid"}), 400
    # Cursors are ours: "<mode>:<roblox cursor>". Modes: c = with Roblox Category
    # hint, n = no hint, v<K> = candidate search variant K. Safe charset/length only.
    if cursor and not re.fullmatch(r"(?:[cn]|v\d{1,2}):[A-Za-z0-9_\-=+/.]{1,500}", cursor):
        return jsonify({"error": "cursor tidak valid"}), 400

    cache_key = f"catbrowse_{group}_{sub}_{sort}_{q.lower()}_{cursor}"
    if not debug:
        cached = cache_get(cache_key)
        if cached: return jsonify(cached)

    try:
        s = get_scraper()
        cfg = ({"asset_types": None, "bundle_types": None, "hint": None,
                "hint_n_only": False, "variants": []}
               if group == "all" else _browse_filter_for(group, sub))
        asset_types, bundle_types = cfg["asset_types"], cfg["bundle_types"]

        roblox_cat = None
        if group != "all":
            roblox_cat = (_BROWSE_TAXONOMY[group]["subs"].get(sub, {}).get("roblox")
                          or _BROWSE_TAXONOMY[group].get("roblox"))

        # Ordered candidate searches: variants (most specific), then the Roblox
        # Category hint, then no hint at all.
        ladder = {}
        for k, v in enumerate(cfg["variants"]): ladder[f"v{k}"] = dict(v)
        if roblox_cat: ladder["c"] = {"Category": roblox_cat}
        ladder["n"] = {}

        if cursor:
            mode_id, rcursor = cursor.split(":", 1)
            if mode_id not in ladder:
                return jsonify({"error": "cursor tidak valid"}), 400
            mode_ids = [mode_id]
        else:
            mode_ids, rcursor = list(ladder), ""

        deadline = time.time() + _BROWSE_BUDGET_S
        chosen, errors, trace, empty_ok = None, [], [], None
        for idx, mode in enumerate(mode_ids):
            if idx > 0 and time.time() > deadline:
                break                      # out of time budget; use what we have
            params = {"Limit": _BROWSE_LIMIT, "SortType": _BROWSE_SORTS[sort],
                      "IncludeNotForSale": "false"}
            params.update(ladder[mode])
            hint = cfg["hint"] if (mode == "n" or not cfg["hint_n_only"]) else None
            keyword = " ".join(x for x in (q, hint) if x)
            if keyword: params["Keyword"] = keyword

            # Real-type filtering is always applied, except when Roblox's own
            # Category already scoped a whole sub-less group (mode c): then we
            # trust it rather than risk hiding legitimate items.
            at, bt = asset_types, bundle_types
            if mode == "c" and not sub and "asset_types" not in _BROWSE_TAXONOMY.get(group, {}):
                at, bt = None, None

            speculative = mode.startswith("v")
            info = {"mode": mode, "params": {k: v for k, v in params.items() if k != "Cursor"}}
            matches, nxt, status, scanned = _browse_collect(
                s, params, rcursor, at, bt, deadline,
                max_pages=(1 if speculative and not cursor else _BROWSE_MAX_PAGES),
                allow_fallback=not speculative, info=info)
            trace.append(info)
            if status == 429:
                return jsonify({"error": "Roblox sedang membatasi pencarian. Coba lagi sebentar lagi."}), 429
            if status != 200 and not matches:
                errors.append(status); continue
            last = idx == len(mode_ids) - 1
            if matches or last or (scanned == 0 and not speculative):
                chosen = (mode, matches, nxt, scanned); break
            # valid response but nothing of the right type -> try the next candidate
            empty_ok = (mode, matches, nxt, scanned)

        if chosen is None and empty_ok is not None:
            chosen = empty_ok              # ran out of candidates/time: an honest "nothing"

        if chosen is None:
            body = {"error": "Pencarian katalog gagal (Roblox HTTP "
                    + "/".join(map(str, errors or ["?"])) + "). Coba filter lain."}
            if debug: body["debug"] = trace
            return jsonify(body), 502

        mode, matches, nxt, _scanned = chosen
        asset_ids  = [i["id"] for i in matches if i.get("itemType", "Asset") == "Asset"  and i.get("id")]
        bundle_ids = [i["id"] for i in matches if i.get("itemType") == "Bundle" and i.get("id")]
        thumbs = _browse_thumbs(s, asset_ids, bundle_ids)

        out_items = []
        for i in matches:
            iid = i.get("id")
            if not iid: continue
            itype = i.get("itemType", "Asset")
            if itype == "Bundle":
                label = "Bundle"
            else:
                label = _BROWSE_ASSET_TYPE_NAMES.get(_browse_asset_type(i.get("assetType")),
                                                     f"Asset {i.get('assetType')}")
            out_items.append({
                "id": iid,
                "itemType": itype,
                "name": i.get("name") or f"Item {iid}",
                "typeLabel": label,
                "creatorName": i.get("creatorName") or "",
                "price": i.get("price"),
                "priceStatus": i.get("priceStatus"),
                "thumbnailUrl": thumbs.get((itype, iid)),
            })

        result = {"items": out_items, "nextCursor": f"{mode}:{nxt}" if nxt else None}
        if debug:
            return jsonify({**result, "debug": {"usedMode": mode, "attempts": trace}})
        cache_set(cache_key, result)
        return jsonify(result)
    except Exception as e:
        return safe_error(e)

@app.get("/api/catalog/items-meta")
def catalog_items_meta():
    """Roblox's own name + thumbnail for a list of items, by ID.
    Used when showing a saved Custom Catalog: the names stored inside a public
    catalog were typed by whoever made it, so they are never trusted for display.
    GET ?assets=1,2,3&bundles=4,5  (max 50 in total)."""
    rl = check_rate_limit("items_meta", limit=30, window_s=60)
    if rl: return rl

    def parse(name):
        out = []
        for part in (request.args.get(name, "") or "").split(","):
            part = part.strip()
            if not part: continue
            if not re.fullmatch(r"\d{1,16}", part): return None
            out.append(int(part))
        return list(dict.fromkeys(out))          # de-duplicate, keep order

    assets, bundles = parse("assets"), parse("bundles")
    if assets is None or bundles is None:
        return jsonify({"error": "ID tidak valid"}), 400
    if not assets and not bundles:
        return jsonify({"items": []})
    if len(assets) + len(bundles) > 50:
        return jsonify({"error": "Maksimal 50 item per permintaan"}), 400

    cache_key = "itemsmeta_" + ",".join(map(str, assets)) + "_" + ",".join(map(str, bundles))
    cached = cache_get(cache_key)
    if cached: return jsonify(cached)

    try:
        s = get_scraper()
        order = [("Asset", i) for i in assets] + [("Bundle", i) for i in bundles]
        found, batch_ok = {}, True
        try:
            for x in _rbx_batch_details(s, [{"itemType": t, "id": i} for t, i in order]):
                found[(x.get("itemType", "Asset"), x.get("id"))] = x
        except Exception as e:
            batch_ok = False
            print(f"[items-meta] batch failed: {type(e).__name__}: {e}")
        if not batch_ok:
            found.update(_rbx_details_each(s, order, time.time() + 6))
            if not found:
                # Nothing came back at all: that's an outage, not "every item was removed".
                return jsonify({"error": "Roblox tidak merespons. Coba lagi sebentar lagi."}), 502
        thumbs = _browse_thumbs(s, assets, bundles)
        items = []
        for t, i in order:
            x = found.get((t, i)) or {}
            items.append({
                "id": i, "itemType": t,
                # False = Roblox returned nothing for this ID (removed, or not a catalog item).
                "available": bool(x),
                "name": x.get("name") or "",
                "creatorName": x.get("creatorName") or "",
                "thumbnailUrl": thumbs.get((t, i)),
            })
        result = {"items": items}
        cache_set(cache_key, result)
        return jsonify(result)
    except Exception as e:
        return safe_error(e)

@app.get("/api/catalog/texture-variants")
def catalog_texture_variants():
    """Tells the frontend which real texture kinds actually exist for an asset, so
    it only shows a "UV Bake" / "Raw Template" choice when there genuinely are two
    (e.g. Layered Clothing with both a ColorMap and a classic fallback template) —
    most items only have one, and shouldn't show a pointless choice."""
    aid = request.args.get("asset_id","")
    if not aid: return jsonify({"error":"asset_id required"}),400
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({"error":"asset_id harus berupa angka"}),400
    try:
        s = get_scraper()
        r = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={file_id}", timeout=20)
        variants = _resolve_all_clothing_textures(r.content) if r.status_code == 200 else []
        return jsonify({"assetId": file_id, "variants": [v["kind"] for v in variants]})
    except Exception as e:
        return safe_error(e)

@app.get("/api/catalog/image")
def catalog_image():
    """Download the raw 2D image for a catalog asset — for items with no 3D mesh at
    all (Profile/Avatar Backgrounds, Decals, plain Images), where OBJ export isn't
    possible because there's no geometry, but the item is genuinely just a picture.
    Optional ?variant=colormap|decal|template forces a specific texture kind, for
    items that have more than one real texture (see /api/catalog/texture-variants)."""
    aid = request.args.get("asset_id","")
    known_name = (request.args.get("name") or "").strip() or None
    variant = (request.args.get("variant") or "").strip().lower() or None
    if not aid: return jsonify({"error":"asset_id required"}),400
    rl = check_rate_limit("item", limit=20, window_s=60)
    if rl: return rl
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({"error":"asset_id harus berupa angka"}),400
    try:
        s = get_scraper()
        item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)
        if variant: safe_name = f"{safe_name}_{variant}"
        content, ctype, ext, tint = _fetch_asset_image_bytes(file_id, s, variant=variant)
        headers = {"Content-Disposition": content_disposition(f"{safe_name}.{ext}")}
        if tint:
            headers["X-Background-Tint"] = ",".join(str(v) for v in tint)
        return Response(content, mimetype=ctype or "image/png", headers=headers)
    except Exception as e:
        return jsonify({"error": f"Gagal mengunduh gambar: {e}"}), 502

def _extract_wrap_layers(raw):
    """Find every WrapLayer (the fitting data Layered Clothing carries) inside a raw
    RBXM/RBXMX asset and return a list of
    {"name": <owning part's name>, "cage_id": str|None, "reference_id": str|None,
     "settings": {...}} dicts.

    Uses the Rust parser service first (it dumps every property generically, so
    WrapLayer.CageMeshId / ReferenceMeshId come through like any other Content prop),
    then the pure-Python chunk decoder as a fallback -- same Rust-first/Python-fallback
    order model_info() already uses. Raises RBXMParseError if the asset isn't an RBXM
    container at all (e.g. a plain .mesh or image), which callers treat as "no cages"."""
    try:
        instances = _parse_model_via_rust_service(raw)
    except Exception:
        instances = None

    layers = []
    if instances is not None:
        by_ref = {i["referent"]: i for i in instances}
        wanted = ("CageOrigin", "ReferenceOrigin", "ImportOrigin", "Order",
                  "Puffiness", "ShrinkFactor", "AutoSkin", "BindOffset")
        for inst in instances:
            if inst.get("class_name") != "WrapLayer":
                continue
            p = inst.get("properties") or {}
            parent = by_ref.get(inst.get("parent_referent")) or {}
            layers.append({
                "name": parent.get("name") or inst.get("name") or "WrapLayer",
                "cage_id": _extract_asset_id_str(p.get("CageMeshId")),
                "reference_id": _extract_asset_id_str(p.get("ReferenceMeshId")),
                "settings": {k: p[k] for k in wanted if k in p},
            })
        return layers

    # Python fallback (no Rust service reachable / configured).
    chunks, _, _ = parse_chunks(raw)
    type_map = parse_inst_chunks(chunks)
    sstrings = parse_shared_strings(chunks)
    for tid, info in type_map.items():
        if info["class_name"] != "WrapLayer":
            continue
        n = info["count"]
        cage_ids, _ = decode_string_like_prop(chunks, tid, "CageMeshId", n, sstrings)
        ref_ids, _ = decode_string_like_prop(chunks, tid, "ReferenceMeshId", n, sstrings)
        for i in range(n):
            layers.append({
                "name": f"WrapLayer{i+1}",
                "cage_id": _extract_asset_id_str(cage_ids[i]),
                "reference_id": _extract_asset_id_str(ref_ids[i]),
                "settings": {},
            })
    return layers

def _get_wrap_layers(file_id, s):
    """Cached wrapper: the CAGES check and the actual download both need this, so
    fetching + parsing the asset twice back-to-back would just double the latency."""
    ck = f"wraplayers_{file_id}"
    cached = cache_get(ck)
    if cached is not None:
        return cached
    raw = fetch_asset_raw_bytes(str(file_id), s)
    try:
        layers = _extract_wrap_layers(raw)
    except RBXMParseError:
        layers = []  # not an RBXM container -> definitely no WrapLayer
    layers = [l for l in layers if l["cage_id"] or l["reference_id"]]
    cache_set(ck, layers)
    return layers

def _convert_cage_mesh(stem, mesh_id, s):
    raw_mesh = fetch_asset_raw_bytes(mesh_id, s)
    # v7 mesh guard: return structured error instead of crashing on dict
    version_header = raw_mesh[:16].decode("utf-8", errors="replace")
    if "version 7." in version_header:
        raise ValueError("unsupported_mesh_version")
    mesh = parse_mesh(raw_mesh, name=stem)
    return mesh_to_obj(mesh), len(mesh.vertices), len(mesh.faces)

@app.get("/api/catalog/cages")
def catalog_cages():
    """Layered Clothing cage export. Layered items carry hidden helper meshes (cages)
    that tell Roblox how the clothing bends over different bodies; creators making
    clothing in Blender need them, and Roblox gives no easy way to download them.
    They live on the item's WrapLayer (CageMeshId + ReferenceMeshId), each a normal
    .mesh asset -- so this reads the raw asset, finds those IDs, converts each mesh to
    OBJ with the existing parser, and packs them (plus cage_info.json with the
    WrapLayer origins/settings) into one ZIP.
    ?check=1 returns just {"hasCages": bool} without fetching any cage mesh, so the
    frontend can decide whether to show the CAGES button at all."""
    aid = request.args.get("asset_id", "")
    known_name = (request.args.get("name") or "").strip() or None
    check_only = (request.args.get("check") or "").lower() in ("1", "true")
    if not aid: return jsonify({"error": "asset_id required"}), 400
    rl = check_rate_limit("cagecheck" if check_only else "item", limit=30 if check_only else 20, window_s=60)
    if rl: return rl
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({"error": "asset_id harus berupa angka"}), 400
    try:
        s = get_scraper()
        layers = _get_wrap_layers(file_id, s)
        if check_only:
            return jsonify({"hasCages": bool(layers), "layerCount": len(layers)})
        if not layers:
            return jsonify({"error": "Item ini tidak punya cage — cage hanya ada di Layered Clothing (jaket, celana, sweater 3D, dll), bukan aksesori/klasik biasa."}), 404

        item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
        safe = lambda t: "".join(c if c.isalnum() or c in " _-" else "_" for c in t).strip() or "item"
        safe_name = safe(item_name)

        tasks = []  # (file stem, mesh id, layer index, which property)
        for idx, l in enumerate(layers):
            prefix = safe_name if len(layers) == 1 else f"{safe_name}_{safe(l['name'])}_{idx+1}"
            if l["cage_id"]:       tasks.append((f"{prefix}_CageMeshId", l["cage_id"], idx, "CageMeshId"))
            if l["reference_id"]:  tasks.append((f"{prefix}_ReferenceMeshId", l["reference_id"], idx, "ReferenceMeshId"))

        results = []  # (stem, ok, obj_text_or_error, verts, faces, layer idx, prop)
        with ThreadPoolExecutor(max_workers=min(BATCH_WORKERS, len(tasks))) as ex:
            futs = {ex.submit(_convert_cage_mesh, stem, mid, s): (stem, idx, prop) for stem, mid, idx, prop in tasks}
            for fut in as_completed(futs):
                stem, idx, prop = futs[fut]
                try:
                    obj_text, nv, nf = fut.result()
                    results.append((stem, True, obj_text, nv, nf, idx, prop))
                except Exception as ce:
                    results.append((stem, False, str(ce), 0, 0, idx, prop))
        results.sort(key=lambda r: r[0])

        if not any(r[1] for r in results):
            return jsonify({"error": f"Cage ditemukan tapi semua gagal dikonversi: {results[0][2]}"}), 502

        info = {
            "item": item_name, "assetId": file_id,
            "layers": [{
                "name": l["name"], "CageMeshId": l["cage_id"], "ReferenceMeshId": l["reference_id"],
                "settings": l["settings"],
                "files": {r[6]: (f"{r[0]}.obj" if r[1] else None) for r in results if r[5] == i},
            } for i, l in enumerate(layers)],
        }
        readme = (
            f"Item : {item_name} (ID {file_id})\n"
            "Isi  : cage Layered Clothing (WrapLayer) dalam format OBJ.\n\n"
            "File:\n" + "\n".join(
                f"- {r[0]}.obj : {'OK — ' + str(r[3]) + ' vertex, ' + str(r[4]) + ' face' if r[1] else 'GAGAL — ' + r[2]}"
                for r in results
            ) + "\n\n"
            "Catatan:\n"
            "- Roblox menyimpan dua mesh cage per item lewat properti WrapLayer.CageMeshId dan\n"
            "  WrapLayer.ReferenceMeshId; file dinamai sesuai nama properti aslinya.\n"
            "- cage_info.json berisi asset ID tiap cage plus origin/setting WrapLayer (Order,\n"
            "  Puffiness, ShrinkFactor, dll) yang dibutuhkan kalau item ini dirakit ulang di Studio.\n"
            "- Mesh ini apa adanya dari Roblox (tanpa tekstur) — import ke Blender sebagai\n"
            "  referensi bentuk saat membuat/menyesuaikan pakaian.\n"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for stem, ok, content, *_rest in results:
                if ok:
                    zf.writestr(f"{stem}.obj", content)
            zf.writestr("cage_info.json", json.dumps(info, indent=2))
            zf.writestr("README.txt", readme)
        buf.seek(0)
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{safe_name}_cages.zip")})
    except Exception as e:
        return safe_error(e)

@app.get("/api/2d/font")
def api_2d_font():
    """Download a Font Family asset — the manifest JSON plus every referenced Face's
    actual font file (.ttf/.otf), packed into one ZIP."""
    aid = request.args.get("id","")
    if not aid: return jsonify({"error":"id required"}),400
    rl = check_rate_limit("item", limit=20, window_s=60)
    if rl: return rl
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({"error":"id harus berupa angka"}),400
    try:
        s = get_scraper()
        family_name, files = fetch_font_package(file_id, s)
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in family_name).strip() or str(file_id)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            _write_package_to_zip(zf, None, files)
            zf.writestr("README.txt",
                f"Font Family: {family_name}\n"
                f"Berisi {len(files)-1} Face (weight/style) + manifest JSON aslinya.\n\n"
                "Import .ttf/.otf ke aplikasi font manapun, atau pakai langsung di\n"
                "Roblox Studio lewat Font.fromId() dengan ID Family ini."
            )
        buf.seek(0)
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{safe_name}_font.zip")})
    except Exception as e:
        return jsonify({"error": f"Gagal mengunduh font: {e}"}), 502

@app.get("/api/2d/video")
def api_2d_video():
    """Download a Video asset. Roblox serves videos as an HLS manifest, not a single
    file — this resolves the manifest chain, downloads every segment, and concatenates
    them into one .ts file (MPEG-TS is concatenation-safe by design). Plays in VLC and
    most ffmpeg-based players. NOT a polished re-muxed .mp4 — that needs an actual
    ffmpeg pass, which this lightweight endpoint deliberately doesn't attempt."""
    aid = request.args.get("id","")
    known_name = (request.args.get("name") or "").strip() or None
    if not aid: return jsonify({"error":"id required"}),400
    rl = check_rate_limit("item", limit=10, window_s=60)
    if rl: return rl
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({"error":"id harus berupa angka"}),400
    try:
        s = get_scraper()
        item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)
        content, seg_count = fetch_video_ts(file_id, s)
        return Response(content, mimetype="video/mp2t",
            headers={"Content-Disposition": content_disposition(f"{safe_name}.ts")})
    except Exception as e:
        return jsonify({"error": f"Gagal mengunduh video: {e}"}), 502

def _resolve_real_clothing_texture(raw_bytes):
    """Resolve the REAL flat texture for an asset that isn't itself a raw image --
    covers both Roblox clothing systems, since they store the real texture
    completely differently and neither is the item's rendered thumbnail:

    - Classic Shirt/Pants: a small XML wrapper with <Content name="ShirtTemplate">
      or "PantsTemplate" pointing at the fixed-layout body-paint template image
      (front/back/limbs cross layout) as a separate asset.
    - Modern Layered Clothing (actual MeshPart geometry with its own custom UV
      unwrap, not the classic template shape at all): the real texture is the
      MeshPart's SurfaceAppearance child's ColorMap -- same resolution priority
      already proven correct in resolve_texture() for the 3D Model Assets flow.
    - Decal.Texture: same idea for plain classic Decal-type assets.

    Priority: SurfaceAppearance.ColorMap > Decal.Texture > Shirt/PantsTemplate --
    matches resolve_texture()'s priority order (SurfaceAppearance is the modern
    system Roblox has been migrating clothing to; a Decal is more specific than a
    whole-body template). Returns the real texture asset ID string, or None if
    this doesn't look like any of these wrapper types (e.g. it's a genuine .mesh
    accessory, where callers should fall back to the thumbnail approximation)."""
    try:
        text = raw_bytes.decode("utf-8", errors="ignore")
    except Exception:
        return None
    # Roblox has used two different URL formats for these Content/url references
    # across different export ages -- newer XML uses rbxassetid://N, but plenty of
    # real assets (like this one) still use the older full
    # http://www.roblox.com/asset/?id=N form. Match either, or this silently finds
    # nothing and falls all the way back to the thumbnail for no reason.
    asset_url_id = r'(?:rbxassetid://|(?:https?://)?(?:www\.)?roblox\.com/asset/?\?id=)(\d+)'
    m = re.search(r'<Content name="ColorMap"[^>]*>\s*<url>\s*' + asset_url_id, text, re.IGNORECASE)
    if m: return m.group(1)
    m = re.search(r'<Content name="(?:ShirtTemplate|PantsTemplate|Texture)"[^>]*>\s*<url>\s*' + asset_url_id, text, re.IGNORECASE)
    return m.group(1) if m else None

def _resolve_all_clothing_textures(raw_bytes):
    """Like _resolve_real_clothing_texture, but returns EVERY distinct texture
    reference found instead of stopping at the first/highest-priority one.
    Needed because some Layered Clothing items genuinely carry both at once:
    a SurfaceAppearance.ColorMap (the real mesh-UV texture) AND a classic
    ShirtTemplate/PantsTemplate fallback (kept for avatar rendering paths that
    don't support Layered Clothing) -- these are two legitimately different,
    both-real images for the same item, not a priority choice between them.

    Returns a list of {"kind": "colormap"|"decal"|"template"|"avatarbackground",
    "id": "<assetId>", ...} dicts, in the same priority order as
    _resolve_real_clothing_texture, deduped by kind (first match per kind wins).
    Empty list if none found."""
    try:
        text = raw_bytes.decode("utf-8", errors="ignore")
    except Exception:
        return []
    asset_url_id = r'(?:rbxassetid://|(?:https?://)?(?:www\.)?roblox\.com/asset/?\?id=)(\d+)'
    results = []
    m = re.search(r'<Content name="ColorMap"[^>]*>\s*<url>\s*' + asset_url_id, text, re.IGNORECASE)
    if m: results.append({"kind": "colormap", "id": m.group(1)})
    m = re.search(r'<Content name="Texture"[^>]*>\s*<url>\s*' + asset_url_id, text, re.IGNORECASE)
    if m: results.append({"kind": "decal", "id": m.group(1)})
    m = re.search(r'<Content name="(?:ShirtTemplate|PantsTemplate)"[^>]*>\s*<url>\s*' + asset_url_id, text, re.IGNORECASE)
    if m: results.append({"kind": "template", "id": m.group(1)})
    # Avatar/Profile Background (AssetType.AvatarBackground, added mid-2026) is
    # wrapped completely differently from the Content/url pattern above: a Folder
    # named "AvatarBackground" holding an IntValue "ImageId" (the REAL flat pattern
    # image asset -- this, not any thumbnail, is what should be downloaded) and a
    # Color3Value "Color" (a tint multiplied onto that image at render time, which
    # this endpoint can't reproduce without an image library, so it's only surfaced
    # to the caller as metadata -- see the X-Background-Tint header on
    # /api/catalog/image). Not recognized before, so this always fell all the way
    # through to the generic thumbnail-CDN fallback below, silently downloading
    # Roblox's un-renderable-item placeholder thumbnail instead of the real asset.
    m = re.search(
        r'<Item class="IntValue"[^>]*>\s*<Properties>\s*<string name="Name">ImageId</string>\s*'
        r'<int name="Value">(\d+)</int>', text, re.IGNORECASE)
    if m:
        entry = {"kind": "avatarbackground", "id": m.group(1)}
        tm = re.search(
            r'<Item class="Color3Value"[^>]*>\s*<Properties>\s*<string name="Name">Color</string>\s*'
            r'<Color3 name="Value">\s*<R>([\d.]+)</R>\s*<G>([\d.]+)</G>\s*<B>([\d.]+)</B>',
            text, re.IGNORECASE)
        if tm:
            entry["tint"] = tuple(round(float(v) * 255) for v in tm.groups())
        results.append(entry)
    return results

@app.get("/api/catalog/download-full")
def catalog_download_full():
    aid = request.args.get("asset_id","")
    fmt = request.args.get("format","gltf").lower()  # "obj" atau "gltf"
    variant = (request.args.get("variant") or "").strip().lower() or None  # "colormap"|"decal"|"template"
    if not aid: return jsonify({"error":"asset_id required"}),400
    rl = check_rate_limit("item", limit=20, window_s=60)
    if rl: return rl
    try:
        s = get_scraper()
        r = s.post("https://catalog.roblox.com/v1/catalog/items/details", json={"items":[{"itemType":"Asset","id":int(aid)}]}, timeout=10)
        d = r.json()
        item = (d.get("data") or [{}])[0]
        if not item: return jsonify({"error":f"Asset {aid} tidak ditemukan"}),404
        name = item.get("name",f"asset_{aid}")
        safe = "".join(c if c.isalnum() or c in" _-" else "_" for c in name).strip()

        # Download asset pakai scraper (bypass Cloudflare 403)
        raw_r = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={aid}", timeout=30)
        raw   = raw_r.content

        # Animation assets are delivered as an RBXM container (the "<roblox!" binary
        # format) with zero mesh geometry -- parse_mesh() below expects Roblox's
        # separate raw .mesh format and has nothing to work with, so without this
        # check it silently falls into the generic parse-failure fallback (no .obj
        # written at all), which is what produced the confusing OBJ-less ZIP. Real
        # mesh/clothing assets are NOT RBXM containers, so parse_chunks() raising
        # here is the expected/common case, not an error -- just proceed normally.
        try:
            _anim_chunks, _, _ = parse_chunks(raw)
            _anim_type_map = parse_inst_chunks(_anim_chunks)
            _anim_found = detect_animation_classes(_anim_type_map)
        except Exception:
            _anim_found = None
        if _anim_found:
            return jsonify({
                "error": f"'{name}' adalah asset animasi ({', '.join(_anim_found)} terdeteksi), bukan mesh 3D — "
                         "animasi cuma berisi data gerakan/tulang, tidak ada geometri untuk diekspor sebagai OBJ. "
                         "Coba tab 🎭 EMOTE / ANIMASI untuk download gerakannya (BVH/GLTF)."
            }), 422

        # Real texture first (Shirt/Pants/Decal wrapper -> actual flat image asset).
        # A thumbnail is a rendered PREVIEW (e.g. a mannequin wearing the shirt) --
        # baking that onto the mesh as if it were the texture is what produced the
        # "whole rendered character" result instead of the actual clothing texture.
        # Only fall back to the thumbnail approximation when this genuinely isn't
        # one of those wrapper types (e.g. a real mesh accessory with no separate
        # texture asset we can resolve this way).
        # When ?variant= is given, honor that specific kind (colormap/decal/template)
        # instead of the default priority match -- some items genuinely have both a
        # modern ColorMap and a classic template at once (see texture-variants).
        tu = None
        if variant:
            all_tex = _resolve_all_clothing_textures(raw)
            match = next((t for t in all_tex if t["kind"] == variant), None)
            real_tex_id = match["id"] if match else None
        else:
            real_tex_id = _resolve_real_clothing_texture(raw)
        if real_tex_id:
            tu = f"https://assetdelivery.roblox.com/v1/asset/?id={real_tex_id}"
        elif variant:
            return jsonify({"error": f"Item ini tidak punya variant '{variant}'"}), 404
        else:
            try:
                th  = s.get(f"https://thumbnails.roblox.com/v1/assets?assetIds={aid}&size=420x420&format=Png",timeout=10).json()
                tu  = (th.get("data") or [{}])[0].get("imageUrl")
            except: tu = None

        buf = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            try:
                # v7 mesh guard: return structured error instead of crashing on dict
                version_header = raw[:16].decode("utf-8", errors="replace")
                if "version 7." in version_header:
                    return jsonify({"error_code": "unsupported_mesh_version", "version": "7.00"}), 415

                mesh  = parse_mesh(raw, name=safe)
                obj_t = mesh_to_obj(mesh, mtl_name=safe)

                if fmt == "gltf" and tu:
                    # GLTF: OBJ + MTL + texture PNG
                    try:
                        tex = s.get(tu, timeout=15).content
                    except Exception:
                        # Resolved texture URL failed to fetch (deleted asset, network
                        # blip, etc) -- fall back to the old thumbnail approach rather
                        # than losing the texture entirely / mislabeling this as a mesh
                        # parse failure below.
                        try:
                            th = s.get(f"https://thumbnails.roblox.com/v1/assets?assetIds={aid}&size=420x420&format=Png", timeout=10).json()
                            fallback_url = (th.get("data") or [{}])[0].get("imageUrl")
                            tex = s.get(fallback_url, timeout=15).content if fallback_url else b""
                        except Exception:
                            tex = b""
                    zf.writestr(f"textures/{safe}.png", tex)
                    mtl_t = "newmtl default\nKd 0.8 0.8 0.8\nmap_Kd textures/" + safe + ".png\n"
                else:
                    # OBJ: geometry + material tanpa texture
                    mtl_t = "newmtl default\nKd 0.8 0.8 0.8\nKa 0.1 0.1 0.1\n"

                zf.writestr(f"{safe}.obj", obj_t)
                zf.writestr(f"{safe}.mtl", mtl_t)

            except Exception as me:
                # Fallback: simpan raw mesh + thumbnail
                ext = ".png" if raw[:4]==b"\x89PNG" else ".mesh"
                zf.writestr(f"{safe}{ext}", raw)
                if tu and fmt=="gltf":
                    try: zf.writestr(f"textures/{safe}_preview.png", s.get(tu,timeout=10).content)
                    except: pass
                zf.writestr("PARSE_ERROR.txt", f"Mesh parse gagal: {me}\nFile mentah disertakan.")

            zf.writestr("README.txt",
                f"Item  : {name}\nFormat: {fmt.upper()}\n\n"
                f"NOMAD SCULPT:\n  Files > Import > {safe}.obj\n"
                + (f"  Material > Base Color > textures/{safe}.png\n" if fmt=="gltf" else "")
                + f"\nPRISMA 3D:\n  + > Import > OBJ > {safe}.obj\n"
                + (f"  Material > Texture > textures/{safe}.png" if fmt=="gltf" else "")
            )

        buf.seek(0)
        fname = f"{safe}_{'gltf' if fmt=='gltf' else 'obj'}.zip"
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{fname}")})
    except Exception as e: return safe_error(e)

@app.get("/")
def frontend():
    base = os.path.join(os.path.dirname(__file__),"..")
    maintenance = get_maintenance_state()
    if maintenance:
        mp = os.path.join(base,"maintenance.html")
        # 503 is never cached, and Retry-After tells crawlers (Googlebot) this is temporary.
        if os.path.exists(mp): return open(mp).read(),503,{"Content-Type":"text/html","Cache-Control":"no-store","Retry-After":"300"}
    p = os.path.join(base,"index.html")
    # s-maxage=30: Vercel's CDN reuses the page for 30s, so most visits never run the
    # function or the Supabase maintenance lookup. A maintenance toggle shows within ~30s.
    if os.path.exists(p): return open(p).read(),200,{"Content-Type":"text/html","Cache-Control":"public, s-maxage=300"}
    return "<h1>Roblox Downloader</h1>"

@app.get("/debug/maintenance")
def debug_maintenance():
    base = os.path.join(os.path.dirname(__file__),"..")
    maintenance = get_maintenance_state()
    mp = os.path.join(base,"maintenance.html")
    ip = os.path.join(base,"index.html")
    return jsonify({
        "maintenance_state": maintenance,
        "supabase_url_set": bool(os.environ.get("SUPABASE_URL")),
        "supabase_key_set": bool(os.environ.get("SUPABASE_KEY")),
        "maintenance_html_exists": os.path.exists(mp),
        "maintenance_html_path": mp,
        "index_html_exists": os.path.exists(ip),
        "index_html_path": ip,
        "cwd": os.getcwd(),
        "file_dir": os.path.dirname(__file__),
        "base_dir": base
    })

@app.get("/Flipbook")
@app.get("/flipbook")
def flipbook_page():
    base = os.path.join(os.path.dirname(__file__),"..")
    p = os.path.join(base,"flipbook.html")
    if os.path.exists(p): return open(p).read(),200,{"Content-Type":"text/html"}
    return "<h1>Flipbook page not found</h1>",404

@app.get("/maintenance")
def maintenance_preview():
    """Preview maintenance page langsung"""
    p=os.path.join(os.path.dirname(__file__),"..","maintenance.html")
    if os.path.exists(p): return open(p).read(),200,{"Content-Type":"text/html"}
    return "Maintenance page not found",404


@app.get("/api/avatar/smart-download")
def avatar_smart_download():
    user = request.args.get("user","")
    if not user: return jsonify({"error":"user required"}),400
    try:
        uid  = resolve(user)
        info = rget(f"https://users.roblox.com/v1/users/{uid}")
        av   = rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
        name = info.get("name",str(uid))
        rig  = av.get("playerAvatarType","R6")
        buf  = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            method = ""
            manifest_url = None
            for _ in range(5):
                try:
                    d = rget(f"https://thumbnails.roblox.com/v1/users/avatar-3d?userId={uid}")
                    item = (d.get("data") or [None])[0]
                    if item and item.get("state")=="Completed":
                        manifest_url = item["imageUrl"]; break
                    if item and item.get("state")=="Blocked": break
                    time.sleep(3)
                except Exception as e:
                    if "401" in str(e) or "403" in str(e): break
                    time.sleep(2)

            if manifest_url:
                try:
                    m = rget(manifest_url)
                    obj_url = m.get("obj"); mtl_url = m.get("mtl"); txs = m.get("textures",[])
                    if obj_url: zf.writestr(f"{name}.obj", rget_bytes(obj_url)); method="real"
                    if mtl_url:
                        mt = rget_bytes(mtl_url).decode("utf-8","replace")
                        for i in range(len(txs)):
                            mt = re.sub(r"map_Kd\s+\S+", f"map_Kd textures/texture_{i}.png", mt, count=1)
                        zf.writestr(f"{name}.mtl", mt)
                    for i,tx in enumerate(txs):
                        try: zf.writestr(f"textures/texture_{i}.png", rget_cdn(fix_url(tx)))
                        except: pass
                except: manifest_url = None

            if not manifest_url:
                obj_t,mtl_t = procedural(av,name)
                mtl_t += f"\nmap_Kd textures/{name}_skin.png"
                zf.writestr(f"{name}.obj", obj_t)
                zf.writestr(f"{name}.mtl", mtl_t)
                method = f"procedural_{rig}"
                try:
                    th = rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")
                    tu = (th.get("data") or [{}])[0].get("imageUrl")
                    if tu: zf.writestr(f"textures/{name}_skin.png", rget_bytes(tu))
                except: pass

            WEAR={"Hat","HairAccessory","FaceAccessory","NeckAccessory","WaistAccessory","BackAccessory","Shirt","Pants","Face"}
            for asset in av.get("assets",[]):
                if asset.get("assetType",{}).get("name","") in WEAR:
                    try:
                        raw = rget_bytes(f"https://assetdelivery.roblox.com/v1/asset/?id={asset['id']}")
                        safe = "".join(c if c.isalnum() else "_" for c in asset["name"][:25])
                        ext = ".png" if raw[:4]==b"\x89PNG" else ".mesh"
                        zf.writestr(f"accessories/{safe}{ext}", raw)
                    except: pass

            zf.writestr("README.txt",
                f"Avatar: {name} | Rig: {rig} | Method: {method}\n\n"
                f"NOMAD SCULPT:\n  Files > Import > {name}.obj\n  Material > Base Color > textures/\n\n"
                f"PRISMA 3D:\n  + > Import > OBJ > {name}.obj\n  Material > Texture > textures/\n\n"
                f"{'NOTE: Procedural model (R6 tidak didukung Roblox 3D API)' if 'procedural' in method else 'Real mesh dari Roblox CDN'}")
        buf.seek(0)
        return Response(buf.read(),mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{name}_avatar.zip")})
    except Exception as e: return safe_error(e)

def get_hash_url(h):
    """Port dari global.js Faizdzn - convert hash ke rbxcdn URL"""
    st = 31
    for ch in h:
        st ^= ord(ch)
    return f"https://t{st % 8}.rbxcdn.com/{h}"

def get_obj_urls(manifest):
    """Convert semua hash di manifest ke URL CDN yang benar"""
    obj_url = get_hash_url(manifest["obj"]) if not manifest["obj"].startswith("http") else manifest["obj"]
    mtl_url = get_hash_url(manifest["mtl"]) if not manifest["mtl"].startswith("http") else manifest["mtl"]
    tex_hashes = manifest.get("textures", [])
    tex_urls   = [get_hash_url(h) if not h.startswith("http") else h for h in tex_hashes]
    return obj_url, mtl_url, tex_hashes, tex_urls

def fix_mtl_textures(mtl_text, tex_hashes, tex_filenames):
    """Replace hash di MTL dengan nama file yang benar (port dari str_replace JS)"""
    for h, fname in zip(tex_hashes, tex_filenames):
        mtl_text = mtl_text.replace(h, fname)
    return mtl_text

_MAP_KD_RE = re.compile(r'(map_Kd\s+)\S+', re.IGNORECASE)

def _rewire_mtl_to_texture(mtl_text, texture_filename):
    """Point every map_Kd line in the .mtl at texture_filename instead of whatever it
    currently references. Used to make a resolved real ColorMap the item's actual
    material texture, instead of leaving it as an unused extra file in the ZIP while
    the .mtl still points at the 3D-thumbnail-manifest bake texture."""
    new_text, n = _MAP_KD_RE.subn(r'\g<1>' + texture_filename, mtl_text)
    if n == 0:
        # No existing map_Kd line to rewrite (material had none) -- append one so
        # the ColorMap still actually gets used as the texture.
        new_text = mtl_text.rstrip() + f"\nmap_Kd {texture_filename}\n"
    return new_text

# ── SHARED: single-asset mesh fetch + bundle resolution ────────────
def _resolve_item_name(file_id, s):
    """Robustly resolve an Asset's display name — mirrors catalog_info's multi-endpoint
    approach using cloudscraper (s), instead of a plain HTTP POST that Cloudflare tends
    to silently block. Cached for CACHE_TTL since names rarely change. Returns the name,
    or None if every attempt fails."""
    ck = f"itemname_{file_id}"
    cached = cache_get(ck)
    if cached: return cached
    endpoints = [
        f"https://catalog.roblox.com/v1/catalog/items/{file_id}/details?itemType=Asset",
        f"https://economy.roblox.com/v2/assets/{file_id}/details",
        f"https://apis.roblox.com/assets/v1/assets/{file_id}",
    ]
    for ep in endpoints:
        try:
            extra_headers = oc_headers() if "apis.roblox.com" in ep else {}
            r = s.get(ep, headers=extra_headers, timeout=10)
            if r.status_code == 200:
                name = r.json().get("name") or r.json().get("displayName")
                if name: cache_set(ck, name); return name
        except: continue
    try:
        r = s.post("https://catalog.roblox.com/v1/catalog/items/details",
                    json={"items":[{"itemType":"Asset","id":file_id}]}, timeout=10)
        if r.status_code == 200:
            name = (r.json().get("data") or [{}])[0].get("name")
            if name: cache_set(ck, name); return name
    except: pass
    return None

def _sniff_image_type(content_bytes, header_ctype=""):
    """Roblox's legacy assetdelivery.roblox.com/v1/asset/?id= endpoint is known to
    sometimes serve genuine PNG/JPEG bytes under a generic or wrong Content-Type
    (e.g. application/octet-stream) rather than image/png or image/jpeg -- trusting
    the HTTP header alone here silently rejects real, valid images. Sniff the
    actual file signature first and only fall back to the header if that's
    inconclusive. Returns (is_image, content_type, extension)."""
    if content_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return True, "image/png", "png"
    if content_bytes[:3] == b"\xff\xd8\xff":
        return True, "image/jpeg", "jpg"
    if content_bytes[:6] in (b"GIF87a", b"GIF89a"):
        return True, "image/gif", "gif"
    if header_ctype.startswith("image/"):
        return True, header_ctype, ("jpg" if "jpeg" in header_ctype else "png")
    return False, header_ctype, None

def _fetch_asset_image_bytes(file_id, s, variant=None):
    """Get the best-available raw 2D image for a catalog asset — used for items that
    have no 3D mesh at all (e.g. the new Profile/Avatar Backgrounds, Decals, Images),
    where OBJ export isn't possible but the item IS just a picture.

    variant: optional "colormap" | "decal" | "template" to force a specific texture
    kind (see _resolve_all_clothing_textures) — for items that carry more than one
    real texture at once (e.g. Layered Clothing with both a modern ColorMap AND a
    classic template fallback). None = best-available default (unchanged behavior).

    Returns (content_bytes, content_type, extension, tint_rgb_or_None). tint_rgb is
    an (r,g,b) 0-255 tuple when the resolved texture came with a render-time color
    tint (currently only Avatar/Profile Backgrounds); None otherwise. Raises if
    nothing works."""
    # 1) Try raw asset delivery — for classic Decal/Image assets this serves the
    #    actual original file bytes, not a re-rendered thumbnail.
    try:
        r = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={file_id}", timeout=20)
        ctype = r.headers.get("content-type","")
        is_img, real_ctype, ext = _sniff_image_type(r.content, ctype)
        if r.status_code == 200 and is_img and not variant:
            return r.content, real_ctype, ext, None
        # 1b) Not a raw image (or a specific variant was requested) -- for
        # Shirt/Pants/Decal/Layered Clothing, assetdelivery instead returns a small
        # XML wrapper pointing at the REAL flat texture(s) as separate asset(s).
        # Resolve whichever one applies and fetch the actual PNG before falling
        # back below.
        if r.status_code == 200:
            all_tex = _resolve_all_clothing_textures(r.content)
            if variant:
                match = next((t for t in all_tex if t["kind"] == variant), None)
                if not match:
                    raise Exception(f"Item ini tidak punya variant '{variant}'")
                real_tex_id = match["id"]
                tint = match.get("tint")
            else:
                real_tex_id = all_tex[0]["id"] if all_tex else None
                tint = all_tex[0].get("tint") if all_tex else None
            if real_tex_id:
                r2 = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={real_tex_id}", timeout=20)
                ctype2 = r2.headers.get("content-type","")
                is_img2, real_ctype2, ext2 = _sniff_image_type(r2.content, ctype2)
                if r2.status_code == 200 and is_img2:
                    return r2.content, real_ctype2, ext2, tint
                # Resolver found the right texture ID, but fetching IT failed (bad
                # status, or genuinely not image bytes) -- this is different from
                # "this item has no resolvable texture at all" and shouldn't be
                # silently swallowed into the generic thumbnail fallback below,
                # since that hides a real, debuggable failure behind a misleading
                # "worked fine, just gave you the wrong picture" result.
                if variant:
                    raise Exception(
                        f"Texture asli ditemukan (id {real_tex_id}) tapi gagal diambil "
                        f"(HTTP {r2.status_code}, content-type {ctype2 or 'unknown'})"
                    )
    except Exception:
        if variant: raise  # a specifically-requested variant should fail loudly, not silently thumbnail

    # 2) Fallback — largest available rendered thumbnail from Roblox's CDN. Only
    #    reached for asset types with no resolvable template (e.g. genuine mesh
    #    accessories) — an approximation, not the real texture, same tradeoff
    #    documented at the top of this function's docstring.
    for size in ["1200x1200","768x768","420x420"]:
        try:
            th = s.get(f"https://thumbnails.roblox.com/v1/assets?assetIds={file_id}&size={size}&format=Png", timeout=15).json()
            entry = (th.get("data") or [{}])[0]
            if entry.get("state") == "Completed" and entry.get("imageUrl"):
                ir = s.get(entry["imageUrl"], timeout=20)
                if ir.status_code == 200:
                    return ir.content, ir.headers.get("content-type","image/png"), "png", None
        except: continue

    raise Exception("Tidak bisa mengambil gambar untuk item ini")

def _fetch_asset_mesh(file_id, s, known_name=None):
    """Fetch one Asset's name + real OBJ/MTL/texture data. Raises on failure.
    Pass known_name (e.g. from the frontend's earlier /api/catalog/info lookup)
    to skip name resolution entirely and guarantee it matches what the user saw."""
    item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
    safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)

    # Check 3D thumbnail state with retries for "Pending"
    max_retries = 3
    base_delay = 0.8  # seconds
    manifest_url = None

    for attempt in range(max_retries):
        r3d = s.get(f"https://thumbnails.roblox.com/v1/assets-thumbnail-3d?assetId={file_id}", timeout=15)
        if r3d.status_code != 200:
            if _is_transient_status(r3d.status_code):
                raise TransientFetchError(f"3D thumbnail error {r3d.status_code}", retry_after=2)
            raise Exception(f"3D thumbnail error {r3d.status_code}")

        data = r3d.json()
        state = data.get("state")
        manifest_url = data.get("imageUrl")

        if state == "Completed" and manifest_url:
            break  # success

        if state == "Pending":
            if attempt < max_retries - 1:
                time.sleep(base_delay * (attempt + 1))
                continue
            # Still pending after retries -> transient
            raise TransientFetchError("3D thumbnail state still Pending after retries", retry_after=5)

        # State is something else (e.g., "Error", "Moderated") -> permanent failure
        raise Exception(f"Item tidak punya model 3D (state: {state or 'unknown'})")

    if not manifest_url:
        raise Exception("Item tidak punya model 3D")

    manifest = s.get(manifest_url, timeout=15).json()
    obj_url, mtl_url, tex_hashes, tex_urls = get_obj_urls(manifest)
    tex_names = [f"{safe_name}_Tex{i+1}.png" for i in range(len(tex_hashes))]

    obj_data  = s.get(obj_url, timeout=30).text
    mtl_raw   = s.get(mtl_url, timeout=15).text
    mtl_fixed = fix_mtl_textures(mtl_raw, tex_hashes, tex_names)
    return item_name, safe_name, obj_data, mtl_fixed, tex_names, tex_urls

class _PackageFiles(list):
    """The files list from _fetch_asset_package, plus an .incomplete flag that is set when a
    texture download failed for a TRANSIENT reason (timeout/network error, HTTP 429/408/5xx).
    Permanent answers (404/403 ...) are not flagged: the asset really has no such texture.
    Callers that cache the result use the flag to avoid pinning a texture-less ZIP."""
    incomplete = False


class TransientFetchError(Exception):
    """Raised when a fetch failed for a transient reason (rate limit, server error, timeout, or pending 3D state).
    The caller should retry or return 503, NOT fall back to an image ZIP."""
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def _is_transient_status(code):
    return code == 429 or code == 408 or code >= 500


def _fetch_asset_package(file_id, s, known_name=None, include_textures=True):
    """Like _fetch_asset_mesh, but also downloads texture bytes and returns everything
    as plain in-memory data — (item_name, safe_name, files:[(filename, content), ...]).
    Does NO zipfile I/O, so it's safe to call concurrently from a worker thread; the
    caller writes the returned files into the ZIP afterwards on the main thread."""
    item_name, safe_name, obj_data, mtl_fixed, tex_names, tex_urls = _fetch_asset_mesh(file_id, s, known_name=known_name)
    files = _PackageFiles([(f"{safe_name}.obj", obj_data), (f"{safe_name}.mtl", mtl_fixed)])
    mtl_index = 1  # position of the .mtl entry in `files` -- rewritten below if a real ColorMap is found
    if include_textures:
        for i, tex_url in enumerate(tex_urls):
            try:
                tb = s.get(tex_url, timeout=20)
                if tb.status_code == 200:
                    files.append((tex_names[i], tb.content))
                elif _is_transient_status(tb.status_code):
                    files.incomplete = True
            except Exception:
                files.incomplete = True

        # ALSO fetch the classic clothing textures directly off the raw asset XML —
        # these are separate, both-real images from the 3D-thumbnail-manifest texture
        # above (which is a bake made for Roblox's 3D preview): SurfaceAppearance's
        # ColorMap is the real mesh-UV texture for modern Layered Clothing, and
        # Shirt/PantsTemplate is the flat body-paint template (torso/arms/legs cross
        # layout) classic clothing actually uses. Best-effort: most non-clothing items
        # (accessories, plain meshes) won't match anything here and that's fine.
        _CLOTHING_TEX_LABELS = {"colormap": "ColorMap", "decal": "Decal", "template": "RobloxTemplate"}
        wired_main_texture = False  # True once ColorMap (or, failing that, Template) has been wired into the .mtl
        try:
            raw_resp = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={file_id}", timeout=30)
            if _is_transient_status(raw_resp.status_code):
                files.incomplete = True
            raw = raw_resp.content
            for tex in _resolve_all_clothing_textures(raw):
                label = _CLOTHING_TEX_LABELS.get(tex["kind"], tex["kind"])
                tex_filename = f"{safe_name}_{label}.png"
                try:
                    tb = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={tex['id']}", timeout=20)
                    if tb.status_code == 200:
                        files.append((tex_filename, tb.content))
                        # ColorMap is the real mesh-UV texture, so it always wins when
                        # present. Template (the flat Shirt/PantsTemplate body-paint
                        # layout) only becomes the main texture as a FALLBACK for classic
                        # clothing that has no ColorMap at all -- it still matches the
                        # exported mesh's UVs (the default avatar body layout), just via
                        # a different, older clothing system. Decal is never auto-wired;
                        # it stays available as an extra file only.
                        if tex["kind"] == "colormap":
                            rewired = _rewire_mtl_to_texture(files[mtl_index][1], tex_filename)
                            files[mtl_index] = (files[mtl_index][0], rewired)
                            wired_main_texture = True
                        # NOTE: the flat Shirt/PantsTemplate is intentionally NOT wired
                        # into the .mtl. Its layout does not match the exported mesh's
                        # UVs (they are baked for the 3D-thumbnail texture, _TexN.png),
                        # so using it renders black / misaligned. It stays in the ZIP
                        # as an extra reference file only.
                        elif _is_transient_status(tb.status_code):
                            files.incomplete = True
                except Exception:
                    files.incomplete = True
        except Exception:
            files.incomplete = True
    return item_name, safe_name, files

def _write_package_to_zip(zf, folder, files):
    prefix = f"{folder}/" if folder else ""
    for fname, content in files:
        zf.writestr(f"{prefix}{fname}", content)

def _resolve_bundle(bundle_id, s):
    """Return {'name','creatorName','price','asset_ids','bundleType','isAnimationBundle'}
    if bundle_id is a valid Bundle, else None.
    Cached for CACHE_TTL — bundle composition rarely changes.

    bundleType comes straight from Roblox: known values are 'BodyParts' (real 3D
    meshes — heads, body parts, etc.) and 'AvatarAnimations' (keyframe/motion data,
    no mesh at all — playing it back on the catalog page shows a generic default
    rig, which is NOT the actual animation and isn't worth exporting as OBJ)."""
    ck = f"bundle_{bundle_id}"
    cached = cache_get(ck)
    if cached is not None: return cached or None  # cache_set(ck, False) marks a confirmed non-bundle
    try:
        r = s.get(f"https://catalog.roblox.com/v1/bundles/{bundle_id}/details", timeout=10)
        if r.status_code != 200:
            cache_set(ck, False); return None
        bd = r.json()
        asset_ids = [it.get("id") for it in bd.get("items", []) if it.get("type") == "Asset" and it.get("id")]
        bundle_type = bd.get("bundleType")
        result = {
            "name": bd.get("name") or f"Bundle {bundle_id}",
            "creatorName": (bd.get("creator") or {}).get("name",""),
            "price": bd.get("price"),
            "asset_ids": asset_ids,
            "bundleType": bundle_type,
            "isAnimationBundle": bundle_type == "AvatarAnimations",
        }
        cache_set(ck, result)
        return result
    except Exception:
        return None

def _bundle_thumbnail(bundle_id, s):
    try:
        th = s.get(f"https://thumbnails.roblox.com/v1/bundles/thumbnails?bundleIds={bundle_id}&size=420x420&format=Png", timeout=10).json()
        return (th.get("data") or [{}])[0].get("imageUrl")
    except Exception:
        return None

# ── Flat 2D assets (e.g. Profile/Avatar Backgrounds) ────────────────
# Roblox added AssetType.AvatarBackground (numeric ID 92) in mid-2026 for the new
# Avatar Backgrounds / profile personalization feature. These are flat images shown
# behind the 3D avatar on a profile page — there is no mesh, no UV, nothing to export
# as OBJ. Source: Roblox engine API history (AssetType.AvatarBackground : 92).
ASSET_TYPE_AVATAR_BACKGROUND = 92

def _is_background_item(item):
    """Best-effort check of a catalog item-details response for AvatarBackground.
    Different Roblox endpoints shape this field differently (assetType / assetTypeId /
    AssetTypeId, numeric or string), so check every plausible key."""
    for k in ("assetType", "assetTypeId", "AssetTypeId", "assetTypeName"):
        v = item.get(k)
        if v is None: continue
        if str(v) == str(ASSET_TYPE_AVATAR_BACKGROUND): return True
        if "avatarbackground" in str(v).lower().replace(" ", ""): return True
    return False

# ── R15 → R6 MESH CONVERSION ───────────────────────────────────────────

# R15 part names → R6 part mapping
_R15_TO_R6_PARTS = {
    "Head": ["Head"],
    "Torso": ["UpperTorso", "LowerTorso"],
    "LeftArm": ["LeftUpperArm", "LeftLowerArm", "LeftHand"],
    "RightArm": ["RightUpperArm", "RightLowerArm", "RightHand"],
    "LeftLeg": ["LeftUpperLeg", "LeftLowerLeg", "LeftFoot"],
    "RightLeg": ["RightUpperLeg", "RightLowerLeg", "RightFoot"],
}

# All R15 part names for detection
_R15_PART_NAMES = {
    "Head", "UpperTorso", "LowerTorso",
    "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightUpperArm", "RightLowerArm", "RightHand",
    "LeftUpperLeg", "LeftLowerLeg", "LeftFoot",
    "RightUpperLeg", "RightLowerLeg", "RightFoot",
}

# All R6 part names for detection
_R6_PART_NAMES = {"Head", "Torso", "LeftArm", "RightArm", "LeftLeg", "RightLeg"}


def _parse_obj_parts(obj_text: str) -> dict:
    """
    Parse OBJ text and return dict of part_name -> {vertices, uvs, normals, faces, material}
    Assumes OBJ uses 'o PartName' for each body part.
    """
    parts = {}
    current_part = None
    vertices = []
    uvs = []
    normals = []
    faces = []
    current_material = None

    def save_part():
        nonlocal current_part, vertices, uvs, normals, faces, current_material
        if current_part and vertices:
            parts[current_part] = {
                "vertices": vertices[:],
                "uvs": uvs[:],
                "normals": normals[:],
                "faces": faces[:],
                "material": current_material,
            }
        vertices = []
        uvs = []
        normals = []
        faces = []
        current_material = None

    for line in obj_text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("o "):
            save_part()
            current_part = line[2:].strip()
        elif line.startswith("v "):
            _, x, y, z = line.split()[:4]
            vertices.append((float(x), float(y), float(z)))
        elif line.startswith("vt "):
            _, u, v = line.split()[:3]
            uvs.append((float(u), float(v)))
        elif line.startswith("vn "):
            _, x, y, z = line.split()[:4]
            normals.append((float(x), float(y), float(z)))
        elif line.startswith("f "):
            # Parse face indices (support v, v/vt, v/vt/vn, v//vn)
            face_verts = []
            for token in line[2:].split():
                v_idx = token.split("/")[0]
                face_verts.append(int(v_idx) - 1)  # OBJ is 1-indexed
            # Triangulate quads if needed
            if len(face_verts) == 4:
                faces.append((face_verts[0], face_verts[1], face_verts[2]))
                faces.append((face_verts[0], face_verts[2], face_verts[3]))
            elif len(face_verts) >= 3:
                faces.append(tuple(face_verts[:3]))
        elif line.startswith("usemtl "):
            current_material = line[7:].strip()

    save_part()
    return parts


def _merge_parts(source_parts: list, part_data: dict, vertex_offset: int = 0):
    """
    Merge multiple source parts into one combined mesh.
    Returns (merged_vertices, merged_uvs, merged_normals, merged_faces, new_vertex_offset)
    """
    merged_verts = []
    merged_uvs = []
    merged_normals = []
    merged_faces = []
    vert_offset = vertex_offset

    for part_name in source_parts:
        if part_name not in part_data:
            continue
        pd = part_data[part_name]
        n_verts = len(pd["vertices"])
        if n_verts == 0:
            continue

        merged_verts.extend(pd["vertices"])
        merged_uvs.extend(pd["uvs"])
        merged_normals.extend(pd["normals"])

        # Remap face indices
        for face in pd["faces"]:
            new_face = tuple(v + vert_offset for v in face)
            merged_faces.append(new_face)

        vert_offset += n_verts

    return merged_verts, merged_uvs, merged_normals, merged_faces, vert_offset


def _build_r6_obj(part_data: dict, materials: list) -> tuple[str, str]:
    """Build OBJ and MTL for R6 from merged part data."""
    obj_lines = ["# R15 to R6 converted avatar", "mtllib avatar.mtl", ""]
    mtl_lines = ["# Materials", ""]

    # Write materials
    seen_mats = set()
    for mat in materials:
        if mat and mat not in seen_mats:
            seen_mats.add(mat)
            mtl_lines.extend([
                f"newmtl {mat}",
                "Kd 0.8 0.8 0.8",
                "Ka 0.2 0.2 0.2",
                "Ks 0.0 0.0 0.0",
                "Ns 10",
                "d 1",
                "",
            ])

    vert_offset = 1  # OBJ is 1-indexed
    for r6_part in ["Head", "Torso", "LeftArm", "RightArm", "LeftLeg", "RightLeg"]:
        r15_parts = _R15_TO_R6_PARTS[r6_part]
        # Check if any source parts exist
        if not any(p in part_data for p in r15_parts):
            continue

        verts, uvs, normals, faces, vert_offset = _merge_parts(
            r15_parts, part_data, vert_offset - 1
        )

        if not verts:
            continue

        # Determine material (use first available)
        mat = None
        for p in r15_parts:
            if p in part_data and part_data[p]["material"]:
                mat = part_data[p]["material"]
                break

        obj_lines.append(f"o {r6_part}")
        if mat:
            obj_lines.append(f"usemtl {mat}")

        for vx, vy, vz in verts:
            obj_lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")

        if uvs:
            obj_lines.append("")
            for u, v in uvs:
                obj_lines.append(f"vt {u:.6f} {v:.6f}")

        if normals:
            obj_lines.append("")
            for nx, ny, nz in normals:
                obj_lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")

        if faces:
            obj_lines.append("")
            for f in faces:
                # OBJ format: v/vt/vn (all 1-indexed)
                face_strs = []
                for vi in f:
                    vi1 = vi + 1
                    vt_idx = vi1 if uvs else ""
                    vn_idx = vi1 if normals else ""
                    if vt_idx and vn_idx:
                        face_strs.append(f"{vi1}/{vt_idx}/{vn_idx}")
                    elif vt_idx:
                        face_strs.append(f"{vi1}/{vt_idx}")
                    elif vn_idx:
                        face_strs.append(f"{vi1}//{vn_idx}")
                    else:
                        face_strs.append(str(vi1))
                obj_lines.append("f " + " ".join(face_strs))

        obj_lines.append("")

    return "\n".join(obj_lines), "\n".join(mtl_lines)


def convert_r15_to_r6(obj_text: str, mtl_text: str) -> tuple[str, str]:
    """
    Convert R15 OBJ mesh to R6 by merging body parts.
    Returns (r6_obj, r6_mtl)
    """
    # Parse parts from OBJ
    part_data = _parse_obj_parts(obj_text)

    # Check if this looks like an R15 model
    r15_parts_found = set(part_data.keys()) & _R15_PART_NAMES
    if not r15_parts_found:
        # Not an R15 model, return as-is
        return obj_text, mtl_text

    # Extract materials from MTL
    materials = []
    for line in mtl_text.splitlines():
        line = line.strip()
        if line.startswith("newmtl "):
            materials.append(line[7:].strip())

    # Build R6 OBJ/MTL
    return _build_r6_obj(part_data, materials)


# ── R6 → R15 MESH CONVERSION ──────────────────────────────────────────────

# R6 part names → R15 part mapping (inverse of _R15_TO_R6_PARTS)
_R6_TO_R15_PARTS = {
    "Head": ["Head"],
    "Torso": ["UpperTorso", "LowerTorso"],
    "LeftArm": ["LeftUpperArm", "LeftLowerArm", "LeftHand"],
    "RightArm": ["RightUpperArm", "RightLowerArm", "RightHand"],
    "LeftLeg": ["LeftUpperLeg", "LeftLowerLeg", "LeftFoot"],
    "RightLeg": ["RightUpperLeg", "RightLowerLeg", "RightFoot"],
}

# R15 joint split ratios within each R6 part (normalized 0=bottom, 1=top)
# Based on actual Roblox R15 rig proportions from procedural()
_R6_TO_R15_SPLIT_RATIOS = {
    # R6 Torso (y=2H to 4H) -> R15 LowerTorso (y=2.5H-3.4H) + UpperTorso (y=3.4H-4.8H)
    # Map R6 torso range to R15 torso range: split at R15 y=3.4H -> R6 y ≈ 2.78H
    # Normalized in R6 torso: (2.78-2)/(4-2) = 0.39 from bottom
    "Torso": [0.39],  # 1 split point -> 2 segments

    # R6 Arms (y=2H to 4H) -> R15 Hand (y=2H-2.5H) + LowerArm (y=2.5H-3.6H) + UpperArm (y=3.6H-4.8H)
    # Map R6 arm (2H-4H) to R15 arm (2H-4.8H)
    # Wrist at R15 y=2.5H -> R6 y = 2 + 0.5/2.8*2 = 2.36H -> normalized 0.18
    # Elbow at R15 y=3.6H -> R6 y = 2 + 1.6/2.8*2 = 3.14H -> normalized 0.57
    "LeftArm": [0.18, 0.57],
    "RightArm": [0.18, 0.57],

    # R6 Legs (y=0 to 2H) -> R15 Foot (y=0-0.3H) + LowerLeg (y=0.3H-1.2H) + UpperLeg (y=1.2H-2.5H)
    # Map R6 leg (0-2H) to R15 leg (0-2.5H)
    # Ankle/Foot at R15 y=0.3H -> R6 y = 0.3/2.5*2 = 0.24H -> normalized 0.12
    # Knee at R15 y=1.2H -> R15 y = 1.2/2.5*2 = 0.96H -> normalized 0.48
    "LeftLeg": [0.12, 0.48],
    "RightLeg": [0.12, 0.48],

    # Head stays as-is (1 segment)
    "Head": [],
}


def _split_part_at_ratios(verts, uvs, normals, faces, split_ratios):
    """
    Split a part at specific Y ratios (normalized 0-1).
    Returns list of (verts, uvs, normals, faces) for each segment.
    """
    if not verts or not split_ratios:
        # No split needed, return as single segment
        return [(verts, uvs, normals, faces)]

    ys = [v[1] for v in verts]
    y_min, y_max = min(ys), max(ys)
    y_range = y_max - y_min

    if y_range == 0:
        return [(verts, uvs, normals, faces)]

    # Add boundaries
    boundaries = [0.0] + sorted(split_ratios) + [1.0]
    num_segments = len(boundaries) - 1

    # Map original vertex index -> (segment, new_index_in_segment)
    vert_to_seg = {}
    seg_verts = [[] for _ in range(num_segments)]
    seg_uvs = [[] for _ in range(num_segments)]
    seg_normals = [[] for _ in range(num_segments)]
    seg_vert_counts = [0] * num_segments

    for i, (vx, vy, vz) in enumerate(verts):
        t = (vy - y_min) / y_range
        # Find which segment this vertex belongs to
        seg = 0
        for j in range(num_segments):
            if boundaries[j] <= t < boundaries[j + 1] or (j == num_segments - 1 and t >= boundaries[j]):
                seg = j
                break
        new_idx = seg_vert_counts[seg]
        vert_to_seg[i] = (seg, new_idx)
        seg_verts[seg].append((vx, vy, vz))
        if i < len(uvs):
            seg_uvs[seg].append(uvs[i])
        if i < len(normals):
            seg_normals[seg].append(normals[i])
        seg_vert_counts[seg] += 1

    # Distribute faces to segments based on majority vertex segment
    seg_faces = [[] for _ in range(num_segments)]
    for face in faces:
        if len(face) < 3:
            continue
        seg_counts = {}
        for vi in face:
            if vi in vert_to_seg:
                seg = vert_to_seg[vi][0]
                seg_counts[seg] = seg_counts.get(seg, 0) + 1
        if seg_counts:
            target_seg = max(seg_counts, key=seg_counts.get)
            new_face = tuple(vert_to_seg[vi][1] for vi in face if vi in vert_to_seg)
            if len(new_face) >= 3:
                seg_faces[target_seg].append(new_face)

    result = []
    for i in range(num_segments):
        result.append((seg_verts[i], seg_uvs[i], seg_normals[i], seg_faces[i]))
    return result


def _split_part(verts, uvs, normals, faces, num_segments):
    """Legacy equal-split fallback (kept for compatibility)."""
    if not verts:
        return [([], [], [], []) for _ in range(num_segments)]

    ys = [v[1] for v in verts]
    y_min, y_max = min(ys), max(ys)
    y_range = y_max - y_min

    if y_range == 0:
        return [([], [], [], []) for _ in range(num_segments)]

    # Equal splits
    split_ratios = [i / num_segments for i in range(1, num_segments)]
    return _split_part_at_ratios(verts, uvs, normals, faces, split_ratios)


def _build_r15_obj(part_data: dict, materials: list) -> tuple[str, str]:
    """Build OBJ and MTL for R15 from split part data."""
    obj_lines = ["# R6 to R15 converted avatar", "mtllib avatar.mtl", ""]
    mtl_lines = ["# Materials", ""]

    # Write materials
    seen_mats = set()
    for mat in materials:
        if mat and mat not in seen_mats:
            seen_mats.add(mat)
            mtl_lines.extend([
                f"newmtl {mat}",
                "Kd 0.8 0.8 0.8",
                "Ka 0.2 0.2 0.2",
                "Ks 0.0 0.0 0.0",
                "Ns 10",
                "d 1",
                "",
            ])

    vert_offset = 1  # OBJ is 1-indexed
    r15_part_order = [
        "Head", "UpperTorso", "LowerTorso",
        "LeftUpperArm", "LeftLowerArm", "LeftHand",
        "RightUpperArm", "RightLowerArm", "RightHand",
        "LeftUpperLeg", "LeftLowerLeg", "LeftFoot",
        "RightUpperLeg", "RightLowerLeg", "RightFoot",
    ]

    for r15_part in r15_part_order:
        # Find which R6 part this R15 part belongs to
        r6_part = None
        seg_idx = 0
        for r6, r15_list in _R6_TO_R15_PARTS.items():
            if r15_part in r15_list:
                r6_part = r6
                seg_idx = r15_list.index(r15_part)
                break

        if not r6_part or r6_part not in part_data:
            continue

        pd = part_data[r6_part]
        split_ratios = _R6_TO_R15_SPLIT_RATIOS.get(r6_part, [])
        segments = _split_part_at_ratios(pd["vertices"], pd["uvs"], pd["normals"], pd["faces"], split_ratios)
        seg_verts, seg_uvs, seg_normals, seg_faces = segments[seg_idx]

        if not seg_verts:
            continue

        # Use the R6 part's material
        mat = pd["material"]

        obj_lines.append(f"o {r15_part}")
        if mat:
            obj_lines.append(f"usemtl {mat}")

        for vx, vy, vz in seg_verts:
            obj_lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")

        if seg_uvs:
            obj_lines.append("")
            for u, v in seg_uvs:
                obj_lines.append(f"vt {u:.6f} {v:.6f}")

        if seg_normals:
            obj_lines.append("")
            for nx, ny, nz in seg_normals:
                obj_lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")

        if seg_faces:
            obj_lines.append("")
            for f in seg_faces:
                face_strs = []
                for vi in f:
                    vi1 = vi + 1
                    vt_idx = vi1 if seg_uvs else ""
                    vn_idx = vi1 if seg_normals else ""
                    if vt_idx and vn_idx:
                        face_strs.append(f"{vi1}/{vt_idx}/{vn_idx}")
                    elif vt_idx:
                        face_strs.append(f"{vi1}/{vt_idx}")
                    elif vn_idx:
                        face_strs.append(f"{vi1}//{vn_idx}")
                    else:
                        face_strs.append(str(vi1))
                obj_lines.append("f " + " ".join(face_strs))

        obj_lines.append("")

    return "\n".join(obj_lines), "\n".join(mtl_lines)


# ── R6 → R15 MESH CONVERSION (using real R15 reference meshes) ───────────────

# Load R15 reference meshes at module init
_R15_REFERENCE_MESHES = {}
try:
    import pickle
    import os

    # Custom unpickler to remap __main__.RobloxMesh -> main.RobloxMesh
    class _RobloxMeshUnpickler(pickle.Unpickler):
        def find_class(self, module, name):
            if module == "__main__" and name == "RobloxMesh":
                return RobloxMesh
            return super().find_class(module, name)

    pkl_path = os.path.join(os.path.dirname(__file__), "..", "r15_reference_meshes.pkl")
    with open(pkl_path, "rb") as f:
        _R15_REFERENCE_MESHES = _RobloxMeshUnpickler(f).load()
except Exception:
    pass  # Will fall back to splitting if reference meshes not available


def _scale_and_position_mesh(mesh: RobloxMesh, target_size: tuple, position: tuple) -> RobloxMesh:
    """Scale mesh to target_size (width, height, depth) and translate by position.
    Normalizes mesh from its local bounds to a unit cube first, then scales to target."""
    tx, ty, tz = target_size
    px, py, pz = position

    # Compute mesh bounds
    if not mesh.vertices:
        return mesh
    xs = [v[0] for v in mesh.vertices]
    ys = [v[1] for v in mesh.vertices]
    zs = [v[2] for v in mesh.vertices]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    # Current size
    cur_x = max_x - min_x
    cur_y = max_y - min_y
    cur_z = max_z - min_z

    # Avoid division by zero
    if cur_x == 0: cur_x = 1
    if cur_y == 0: cur_y = 1
    if cur_z == 0: cur_z = 1

    # Scale factors to normalize to unit cube, then to target size
    scale_x = tx / cur_x
    scale_y = ty / cur_y
    scale_z = tz / cur_z

    # Center of mesh
    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2
    center_z = (min_z + max_z) / 2

    # Transform: translate to origin, scale, translate to target position
    new_verts = []
    for vx, vy, vz in mesh.vertices:
        # Translate to origin (center at 0,0,0)
        vx -= center_x
        vy -= center_y
        vz -= center_z
        # Scale to target size
        vx *= scale_x
        vy *= scale_y
        vz *= scale_z
        # Translate to target position
        vx += px
        vy += py
        vz += pz
        new_verts.append((vx, vy, vz))

    # Normals: for non-uniform scaling, should use inverse transpose
    # For simplicity, keep original normals (they're unit length)
    # TODO: properly transform normals for non-uniform scaling
    return RobloxMesh(
        vertices=new_verts,
        normals=mesh.normals[:],
        uvs=mesh.uvs[:],
        faces=mesh.faces[:],
        version=mesh.version,
        name=mesh.name
    )


def _build_r15_from_reference(av: dict, name: str, base_material: str = "body") -> tuple[str, str]:
    """
    Build R15 avatar from real reference meshes scaled to avatar body scales.
    Similar to procedural() but uses actual R15 mesh geometry.
    """
    sc = av.get("scales", {})
    bco = av.get("bodyColors", {})
    W = sc.get("width", 1)
    H = sc.get("height", 1)
    HD = sc.get("head", 1)
    D = sc.get("depth", 1)

    # R15 part definitions with reference mesh names, positions, and scales
    # Based on procedural() R15 layout but using reference mesh bounding boxes
    parts = [
        # (ref_mesh_name, color_id, cx, cy, cz, sx, sy, sz)
        # Torso parts
        ("UpperTorso", bco.get("torsoColorId", 23), 0, 4.1*H, 0, 2*W, 1.4*H, D),
        ("LowerTorso", bco.get("torsoColorId", 23), 0, 2.95*H, 0, 1.8*W, 0.9*H, 0.9*D),
        # Left arm
        ("LeftUpperArm", bco.get("leftArmColorId", 1004), -1.45*W, 4.2*H, 0, 0.9*W, 1.2*H, 0.9*D),
        ("LeftLowerArm", bco.get("leftArmColorId", 1004), -1.45*W, 3.05*H, 0, 0.85*W, 1.1*H, 0.85*D),
        ("LeftHand", bco.get("leftArmColorId", 1004), -1.45*W, 2.15*H, 0, 0.8*W, 0.3*H, 0.8*D),
        # Right arm
        ("RightUpperArm", bco.get("rightArmColorId", 1004), 1.45*W, 4.2*H, 0, 0.9*W, 1.2*H, 0.9*D),
        ("RightLowerArm", bco.get("rightArmColorId", 1004), 1.45*W, 3.05*H, 0, 0.85*W, 1.1*H, 0.85*D),
        ("RightHand", bco.get("rightArmColorId", 1004), 1.45*W, 2.15*H, 0, 0.8*W, 0.3*H, 0.8*D),
        # Left leg
        ("LeftUpperLeg", bco.get("leftLegColorId", 194), -0.55*W, 1.85*H, 0, 0.9*W, 1.3*H, 0.9*D),
        ("LeftLowerLeg", bco.get("leftLegColorId", 194), -0.55*W, 0.6*H, 0, 0.85*W, 1.2*H, 0.85*D),
        ("LeftFoot", bco.get("leftLegColorId", 194), -0.55*W, 0.15*H, 0, 0.85*W, 0.3*H, 0.85*D),
        # Right leg
        ("RightUpperLeg", bco.get("rightLegColorId", 194), 0.55*W, 1.85*H, 0, 0.9*W, 1.3*H, 0.9*D),
        ("RightLowerLeg", bco.get("rightLegColorId", 194), 0.55*W, 0.6*H, 0, 0.85*W, 1.2*H, 0.85*D),
        ("RightFoot", bco.get("rightLegColorId", 194), 0.55*W, 0.15*H, 0, 0.85*W, 0.3*H, 0.85*D),
    ]

    # Head uses the original R6 head mesh (or procedural box if no ref)
    head_color = bco.get("headColorId", 1004)
    head_size = 1.2 * HD
    parts.append(("Head", head_color, 0, 4.8*H + 0.6*HD, 0, head_size, head_size, 1.1*head_size))

    obj_lines = [f"# R6 to R15 converted avatar (real R15 meshes)", "mtllib avatar.mtl", ""]
    mtl_lines = ["# Materials", ""]

    # Write materials
    seen_mats = set()
    for mat in [base_material]:
        if mat and mat not in seen_mats:
            seen_mats.add(mat)
            mtl_lines.extend([
                f"newmtl {mat}",
                "Kd 0.8 0.8 0.8", "Ka 0.2 0.2 0.2", "Ks 0.0 0.0 0.0",
                "Ns 10", "d 1", ""
            ])

    # Also add materials for each body color
    for _, cid, _, _, _, _, _, _ in parts:
        mat = f"m{cid}"
        if mat not in seen_mats:
            seen_mats.add(mat)
            r, g, b = bc(cid)
            mtl_lines.extend([
                f"newmtl {mat}",
                f"Kd {r:.4f} {g:.4f} {b:.4f}",
                "Ka 0.2 0.2 0.2", "Ks 0.0 0.0 0.0", "Ns 10", "d 1", ""
            ])

    vert_offset = 1
    for ref_name, cid, cx, cy, cz, sx, sy, sz in parts:
        ref_mesh = _R15_REFERENCE_MESHES.get(ref_name)
        if ref_mesh is None:
            # Fallback: create procedural box
            obj_lines.append(f"o {ref_name}")
            mat = f"m{cid}"
            obj_lines.append(f"usemtl {mat}")
            hx, hy, hz = sx/2, sy/2, sz/2
            v = [
                (cx-hx, cy-hy, cz-hz), (cx+hx, cy-hy, cz-hz), (cx+hx, cy+hy, cz-hz), (cx-hx, cy+hy, cz-hz),
                (cx-hx, cy-hy, cz+hz), (cx+hx, cy-hy, cz+hz), (cx+hx, cy+hy, cz+hz), (cx-hx, cy+hy, cz+hz)
            ]
            for vx, vy, vz in v:
                obj_lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
            obj_lines.append("")
            f = [(1,2,3,4),(5,8,7,6),(1,5,6,2),(2,6,7,3),(3,7,8,4),(4,8,5,1)]
            for face in f:
                obj_lines.append("f " + " ".join(str(vert_offset+i-1) for i in face))
            vert_offset += 8
            obj_lines.append("")
            continue

        # Scale reference mesh to target size
        # Reference meshes are roughly 2x2x2 (from -1 to 1), so scale by half-dimensions
        scaled = _scale_and_position_mesh(ref_mesh, (sx, sy, sz), (cx, cy, cz))

        mat = f"m{cid}"
        obj_lines.append(f"o {ref_name}")
        obj_lines.append(f"usemtl {mat}")

        for vx, vy, vz in scaled.vertices:
            obj_lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")

        if scaled.uvs:
            obj_lines.append("")
            for u, v in scaled.uvs:
                obj_lines.append(f"vt {u:.6f} {v:.6f}")

        if scaled.normals:
            obj_lines.append("")
            for nx, ny, nz in scaled.normals:
                obj_lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")

        if scaled.faces:
            obj_lines.append("")
            for face in scaled.faces:
                face_strs = []
                for vi in face:
                    vi1 = vi + vert_offset
                    vt_idx = vi1 if scaled.uvs else ""
                    vn_idx = vi1 if scaled.normals else ""
                    if vt_idx and vn_idx:
                        face_strs.append(f"{vi1}/{vt_idx}/{vn_idx}")
                    elif vt_idx:
                        face_strs.append(f"{vi1}/{vt_idx}")
                    elif vn_idx:
                        face_strs.append(f"{vi1}//{vn_idx}")
                    else:
                        face_strs.append(str(vi1))
                obj_lines.append("f " + " ".join(face_strs))

        vert_offset += len(scaled.vertices)
        obj_lines.append("")

    return "\n".join(obj_lines), "\n".join(mtl_lines)


def convert_r6_to_r15(obj_text: str, mtl_text: str, av: dict = None, name: str = "avatar") -> tuple[str, str]:
    """
    Convert R6 avatar to R15 using real R15 reference meshes scaled to body proportions.
    If av is provided, uses body scales/colors from it. Otherwise falls back to splitting.
    """
    # If we have avatar data and reference meshes, build proper R15 model
    if av and _R15_REFERENCE_MESHES:
        try:
            # Extract base material from MTL
            base_material = "body"
            for line in mtl_text.splitlines():
                if line.strip().startswith("newmtl "):
                    base_material = line.strip()[7:]
                    break
            return _build_r15_from_reference(av, name, base_material)
        except Exception:
            pass  # Fall back to splitting

    # Fallback: parse and split (original method)
    part_data = _parse_obj_parts(obj_text)
    r6_parts_found = set(part_data.keys()) & _R6_PART_NAMES
    if not r6_parts_found:
        return obj_text, mtl_text

    materials = []
    for line in mtl_text.splitlines():
        if line.strip().startswith("newmtl "):
            materials.append(line.strip()[7:])

    return _build_r15_obj(part_data, materials)


@app.get("/api/v2/avatar")
def avatar_v2():
    """Avatar download - real mesh + UV texture, with optional R15⇄R6 conversion"""
    user = request.args.get("user", "")
    fmt = request.args.get("format", "gltf").lower()
    convert_to_r6 = request.args.get("convert_to_r6", "false").lower() == "true"
    convert_to_r15 = request.args.get("convert_to_r15", "false").lower() == "true"
    if not user:
        return jsonify({"error": "user required"}), 400
    try:
        uid = resolve(user)
        info = rget(f"https://users.roblox.com/v1/users/{uid}")
        av = rget(f"https://avatar.roblox.com/v1/users/{uid}/avatar")
        name = info.get("name", str(uid))
        rig = av.get("playerAvatarType", "R6")
        s = get_scraper()

        manifest_url = get_3d_manifest(uid)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            if manifest_url:
                m = s.get(manifest_url, timeout=15).json()
                obj_url, mtl_url, tex_hashes, tex_urls = get_obj_urls(m)
                tex_names = [f"{name}_Tex{i+1}.png" for i in range(len(tex_hashes))]

                obj_data = s.get(obj_url, timeout=30).text
                mtl_raw = s.get(mtl_url, timeout=15).text
                mtl_fixed = fix_mtl_textures(mtl_raw, tex_hashes, tex_names)

                # Convert R15 to R6 if requested and avatar is R15
                if convert_to_r6 and rig == "R15":
                    obj_data, mtl_fixed = convert_r15_to_r6(obj_data, mtl_fixed)
                    rig = "R6"  # Update rig type in output
                    method = "real_mesh_r15_to_r6"
                # Convert R6 to R15 if requested and avatar is R6
                elif convert_to_r15 and rig == "R6":
                    obj_data, mtl_fixed = convert_r6_to_r15(obj_data, mtl_fixed)
                    rig = "R15"  # Update rig type in output
                    method = "real_mesh_r6_to_r15"
                else:
                    method = "real_mesh"

                zf.writestr(f"{name}.obj", obj_data)
                zf.writestr(f"{name}.mtl", mtl_fixed)

                if fmt == "gltf":
                    for i, tex_url in enumerate(tex_urls):
                        try:
                            tb = s.get(tex_url, timeout=20)
                            if tb.status_code == 200:
                                zf.writestr(tex_names[i], tb.content)
                        except:
                            pass

            else:
                obj_t, mtl_t = procedural(av, name)
                mtl_t += f"\nmap_Kd {name}_skin.png"
                zf.writestr(f"{name}.obj", obj_t)
                zf.writestr(f"{name}.mtl", mtl_t)
                try:
                    th = rget(f"https://thumbnails.roblox.com/v1/users/avatar?userIds={uid}&size=420x420&format=Png")
                    thu = (th.get("data") or [{}])[0].get("imageUrl")
                    if thu:
                        zf.writestr(f"{name}_skin.png", rget_bytes(thu))
                except:
                    pass
                method = f"procedural_{rig}"

            zf.writestr("README.txt",
                f"Avatar : {name}\nRig    : {rig}\nMethod : {method}\n\n"
                f"NOMAD SCULPT:\n  Files > Import > {name}.obj\n"
                f"  Tap mesh > Material > Base Color > load texture PNG\n\n"
                f"PRISMA 3D:\n  + > Import > OBJ > {name}.obj\n"
                f"  Material > Texture > pilih texture PNG")

        buf.seek(0)
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{name}_avatar.zip")})
    except Exception as e:
        return handle_roblox_error(e, "avatar_download")

BATCH_WORKERS = 6  # concurrent Roblox fetches per request — enough to cut wall time
                    # meaningfully within Vercel's function timeout, low enough not to
                    # look like abuse to Roblox's Cloudflare protection

# ── FBX EXPORT (Catalog only) ─────────────────────────────────────────────
# Pure-Python binary FBX 7.4 writer (struct + zlib only, no new dependencies, so
# it runs on Vercel serverless where Blender/bpy cannot). It converts the OBJ+MTL
# that the Catalog item download already produces into a static-mesh .fbx:
# geometry, normals, UVs, one material and (if the MTL has one) a diffuse texture.
# Deliberately NOT wired into item-batch (Packed), avatar or any other feature.
# No skeleton/skinning/animation -- static meshes only.
import array as _fbx_array
import sys as _fbx_sys
import zlib as _fbx_zlib

_FBX_VERSION = 7400
_FBX_NULL_RECORD = b"\x00" * 13   # sentinel that closes a node's children (7.4: 13 bytes)


class _FbxNode:
    __slots__ = ("name", "props", "children")

    def __init__(self, name, props=None):
        self.name = name
        self.props = props or []     # [(type_char, value), ...]
        self.children = []

    def add(self, name, *props):
        n = _FbxNode(name, list(props))
        self.children.append(n)
        return n


def _fbx_prop(p):
    t, v = p
    if t == "C":
        return b"C" + struct.pack("<B", 1 if v else 0)
    if t == "I":
        return b"I" + struct.pack("<i", int(v))
    if t == "L":
        return b"L" + struct.pack("<q", int(v))
    if t == "D":
        return b"D" + struct.pack("<d", float(v))
    if t == "S":
        data = v if isinstance(v, bytes) else str(v).encode("utf-8")
        return b"S" + struct.pack("<I", len(data)) + data
    if t == "R":
        return b"R" + struct.pack("<I", len(v)) + bytes(v)
    if t in ("d", "i"):
        arr = _fbx_array.array(t, v)
        if _fbx_sys.byteorder == "big":
            arr.byteswap()
        raw = arr.tobytes()
        comp = _fbx_zlib.compress(raw, 6)
        if len(comp) < len(raw):
            enc, data = 1, comp
        else:
            enc, data = 0, raw
        return t.encode() + struct.pack("<III", len(v), enc, len(data)) + data
    raise ValueError(f"unknown FBX property type {t!r}")


def _fbx_write_node(out, node):
    start = len(out)
    blob = b"".join(_fbx_prop(p) for p in node.props)
    name = node.name.encode("ascii")
    out += b"\x00\x00\x00\x00"                                  # end offset (patched below)
    out += struct.pack("<II", len(node.props), len(blob))
    out += struct.pack("<B", len(name)) + name + blob
    for c in node.children:
        _fbx_write_node(out, c)
    if node.children:
        out += _FBX_NULL_RECORD
    struct.pack_into("<I", out, start, len(out))                # absolute offset of node end


def _fbx_p70(parent, name, ptype, label, flags, *vals):
    """One Properties70 entry. vals are (type_char, value) tuples."""
    parent.add("P", ("S", name), ("S", ptype), ("S", label), ("S", flags), *vals)


def _fbx_name(name, cls):
    return ("S", name.replace("\x00", "").encode("utf-8") + b"\x00\x01" + cls.encode("ascii"))


def _obj_parse(obj_text):
    """Minimal OBJ reader -> (verts, uvs, normals, polys); poly = [(vi, ti, ni), ...] 0-based, -1 = absent."""
    verts, uvs, norms, polys = [], [], [], []
    for line in obj_text.splitlines():
        if not line or line[0] == "#":
            continue
        p = line.split()
        if not p:
            continue
        k = p[0]
        if k == "v" and len(p) >= 4:
            verts.append((float(p[1]), float(p[2]), float(p[3])))
        elif k == "vt" and len(p) >= 2:
            uvs.append((float(p[1]), float(p[2]) if len(p) > 2 else 0.0))
        elif k == "vn" and len(p) >= 4:
            norms.append((float(p[1]), float(p[2]), float(p[3])))
        elif k == "f" and len(p) >= 4:
            poly = []
            for tok in p[1:]:
                f = tok.split("/")
                vi = int(f[0])
                ti = int(f[1]) if len(f) > 1 and f[1] else 0
                ni = int(f[2]) if len(f) > 2 and f[2] else 0
                vi = vi + len(verts) if vi < 0 else vi - 1
                ti = (ti + len(uvs) if ti < 0 else ti - 1) if ti else -1
                ni = (ni + len(norms) if ni < 0 else ni - 1) if ni else -1
                poly.append((vi, ti, ni))
            polys.append(poly)
    return verts, uvs, norms, polys


def _mtl_basics(mtl_text):
    """(diffuse_rgb, texture_basename_or_None) from an MTL string."""
    kd, tex = (0.8, 0.8, 0.8), None
    for line in (mtl_text or "").splitlines():
        p = line.strip().split()
        if len(p) >= 4 and p[0] == "Kd":
            try:
                kd = (float(p[1]), float(p[2]), float(p[3]))
            except ValueError:
                pass
        elif len(p) >= 2 and p[0] == "map_Kd" and tex is None:
            tex = p[-1].replace("\\", "/").split("/")[-1]
    return kd, tex


def obj_to_fbx_bytes(obj_text, mtl_text="", name="mesh"):
    """OBJ (+MTL) text -> binary FBX 7.4 bytes. Raises ValueError on an unusable mesh."""
    verts, uvs, norms, polys = _obj_parse(obj_text)
    if not verts or not polys:
        raise ValueError("mesh kosong (tidak ada vertex/face)")
    nv, nt, nn = len(verts), len(uvs), len(norms)
    for poly in polys:
        for vi, ti, ni in poly:
            if not (0 <= vi < nv) or ti >= nt or ni >= nn:
                raise ValueError("index OBJ di luar jangkauan")
    has_uv = nt > 0 and all(ti >= 0 for poly in polys for _, ti, _ in poly)
    has_nrm = nn > 0 and all(ni >= 0 for poly in polys for _, _, ni in poly)

    vflat = [c for v in verts for c in v]
    pvi, uvidx, nflat = [], [], []
    for poly in polys:
        last = len(poly) - 1
        for i, (vi, ti, ni) in enumerate(poly):
            pvi.append(-vi - 1 if i == last else vi)   # last index of a polygon is stored as ~index
            if has_uv:
                uvidx.append(ti)
            if has_nrm:
                nflat.extend(norms[ni])
    uvflat = [c for t in uvs for c in t] if has_uv else []

    base = re.sub(r"[^A-Za-z0-9_\-]", "_", str(name))[:60] or "mesh"
    kd, tex = _mtl_basics(mtl_text)
    ID_MODEL, ID_GEO, ID_MAT, ID_TEX = 2000001, 2000002, 2000003, 2000004

    out = bytearray(b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", _FBX_VERSION))
    top = []

    # header
    hdr = _FbxNode("FBXHeaderExtension")
    hdr.add("FBXHeaderVersion", ("I", 1003))
    hdr.add("FBXVersion", ("I", _FBX_VERSION))
    ts = hdr.add("CreationTimeStamp")
    now = time.gmtime()
    ts.add("Version", ("I", 1000))
    for key, val in (("Year", now.tm_year), ("Month", now.tm_mon), ("Day", now.tm_mday),
                     ("Hour", now.tm_hour), ("Minute", now.tm_min), ("Second", now.tm_sec),
                     ("Millisecond", 0)):
        ts.add(key, ("I", val))
    hdr.add("Creator", ("S", "3DRBXMT"))
    top.append(hdr)
    top.append(_FbxNode("FileId", [("R", b"\x28\xb3\x2a\xeb\xb6\x24\xcc\xc2\xbf\xc8\xb0\x2a\xa9\x2b\xfc\xf1")]))
    top.append(_FbxNode("CreationTime", [("S", "1970-01-01 10:00:00:000")]))
    top.append(_FbxNode("Creator", [("S", "3DRBXMT")]))

    # global settings: Y-up, right-handed, 1 unit = 1 (Roblox studs are kept as-is)
    gs = _FbxNode("GlobalSettings")
    gs.add("Version", ("I", 1000))
    gp = gs.add("Properties70")
    for pn, pv in (("UpAxis", 1), ("UpAxisSign", 1), ("FrontAxis", 2), ("FrontAxisSign", 1),
                   ("CoordAxis", 0), ("CoordAxisSign", 1), ("OriginalUpAxis", -1), ("OriginalUpAxisSign", 1)):
        _fbx_p70(gp, pn, "int", "Integer", "", ("I", pv))
    _fbx_p70(gp, "UnitScaleFactor", "double", "Number", "", ("D", 1.0))
    _fbx_p70(gp, "OriginalUnitScaleFactor", "double", "Number", "", ("D", 1.0))
    top.append(gs)

    docs = _FbxNode("Documents")
    docs.add("Count", ("I", 1))
    doc = docs.add("Document", ("L", 1000000), ("S", ""), ("S", "Scene"))
    doc.add("RootNode", ("L", 0))
    top.append(docs)

    defs = _FbxNode("Definitions")
    defs.add("Version", ("I", 100))
    kinds = [("GlobalSettings", 1), ("Model", 1), ("Geometry", 1), ("Material", 1)]
    if tex:
        kinds.append(("Texture", 1))
    defs.add("Count", ("I", sum(c for _, c in kinds)))
    for kname, kcount in kinds:
        defs.add("ObjectType", ("S", kname)).add("Count", ("I", kcount))
    top.append(defs)

    objs = _FbxNode("Objects")
    geo = objs.add("Geometry", ("L", ID_GEO), _fbx_name(base, "Geometry"), ("S", "Mesh"))
    geo.add("GeometryVersion", ("I", 124))
    geo.add("Vertices", ("d", vflat))
    geo.add("PolygonVertexIndex", ("i", pvi))
    layer = _FbxNode("Layer", [("I", 0)])
    layer.add("Version", ("I", 100))
    if has_nrm:
        le = geo.add("LayerElementNormal", ("I", 0))
        le.add("Version", ("I", 101))
        le.add("Name", ("S", ""))
        le.add("MappingInformationType", ("S", "ByPolygonVertex"))
        le.add("ReferenceInformationType", ("S", "Direct"))
        le.add("Normals", ("d", nflat))
        e = layer.add("LayerElement")
        e.add("Type", ("S", "LayerElementNormal"))
        e.add("TypedIndex", ("I", 0))
    if has_uv:
        le = geo.add("LayerElementUV", ("I", 0))
        le.add("Version", ("I", 101))
        le.add("Name", ("S", "UVMap"))
        le.add("MappingInformationType", ("S", "ByPolygonVertex"))
        le.add("ReferenceInformationType", ("S", "IndexToDirect"))
        le.add("UV", ("d", uvflat))
        le.add("UVIndex", ("i", uvidx))
        e = layer.add("LayerElement")
        e.add("Type", ("S", "LayerElementUV"))
        e.add("TypedIndex", ("I", 0))
    le = geo.add("LayerElementMaterial", ("I", 0))
    le.add("Version", ("I", 101))
    le.add("Name", ("S", ""))
    le.add("MappingInformationType", ("S", "AllSame"))
    le.add("ReferenceInformationType", ("S", "IndexToDirect"))
    le.add("Materials", ("i", [0]))
    e = layer.add("LayerElement")
    e.add("Type", ("S", "LayerElementMaterial"))
    e.add("TypedIndex", ("I", 0))
    geo.children.append(layer)

    model = objs.add("Model", ("L", ID_MODEL), _fbx_name(base, "Model"), ("S", "Mesh"))
    model.add("Version", ("I", 232))
    mp = model.add("Properties70")
    _fbx_p70(mp, "Lcl Translation", "Lcl Translation", "", "A", ("D", 0.0), ("D", 0.0), ("D", 0.0))
    _fbx_p70(mp, "Lcl Rotation", "Lcl Rotation", "", "A", ("D", 0.0), ("D", 0.0), ("D", 0.0))
    _fbx_p70(mp, "Lcl Scaling", "Lcl Scaling", "", "A", ("D", 1.0), ("D", 1.0), ("D", 1.0))
    model.add("Shading", ("C", True))
    model.add("Culling", ("S", "CullingOff"))

    mat = objs.add("Material", ("L", ID_MAT), _fbx_name(base + "_mat", "Material"), ("S", ""))
    mat.add("Version", ("I", 102))
    mat.add("ShadingModel", ("S", "phong"))
    mat.add("MultiLayer", ("I", 0))
    matp = mat.add("Properties70")
    _fbx_p70(matp, "DiffuseColor", "Color", "", "A", ("D", kd[0]), ("D", kd[1]), ("D", kd[2]))
    _fbx_p70(matp, "DiffuseFactor", "Number", "", "A", ("D", 1.0))

    if tex:
        t = objs.add("Texture", ("L", ID_TEX), _fbx_name(os.path.splitext(tex)[0], "Texture"), ("S", ""))
        t.add("Type", ("S", "TextureVideoClip"))
        t.add("Version", ("I", 202))
        t.add("TextureName", _fbx_name(os.path.splitext(tex)[0], "Texture"))
        t.add("FileName", ("S", tex))
        t.add("RelativeFilename", ("S", tex))
        t.add("ModelUVTranslation", ("D", 0.0), ("D", 0.0))
        t.add("ModelUVScaling", ("D", 1.0), ("D", 1.0))
        t.add("Texture_Alpha_Source", ("S", "None"))
        t.add("Cropping", ("I", 0), ("I", 0), ("I", 0), ("I", 0))
    top.append(objs)

    conn = _FbxNode("Connections")
    conn.add("C", ("S", "OO"), ("L", ID_MODEL), ("L", 0))
    conn.add("C", ("S", "OO"), ("L", ID_GEO), ("L", ID_MODEL))
    conn.add("C", ("S", "OO"), ("L", ID_MAT), ("L", ID_MODEL))
    if tex:
        conn.add("C", ("S", "OP"), ("L", ID_TEX), ("L", ID_MAT), ("S", "DiffuseColor"))
    top.append(conn)
    takes = _FbxNode("Takes")
    takes.add("Current", ("S", ""))
    top.append(takes)

    for node in top:
        _fbx_write_node(out, node)

    # footer (fixed layout, mirrors what FBX SDK / Blender write)
    out += _FBX_NULL_RECORD
    out += b"\xfa\xbc\xab\x09\xd0\xc8\xd4\x66\xb1\x76\xfb\x83\x1c\xf7\x26\x7e"
    out += b"\x00" * 4
    pad = ((len(out) + 15) & ~15) - len(out)
    out += b"\x00" * (pad if pad else 16)
    out += struct.pack("<I", _FBX_VERSION)
    out += b"\x00" * 120
    out += b"\xf8\x5a\x8c\x6a\xde\xf5\xd9\x7e\xec\xe9\x0c\xe3\x75\x8f\x29\x0b"
    return bytes(out)


def _fbx_convert_package_files(files):
    """Catalog FBX: swap each (stem.obj + stem.mtl) pair in a package for stem.fbx.
    Textures and any other files are kept. A pair that fails to convert is left as
    OBJ+MTL so the user still gets something. -> (new_files, converted_count, errors)"""
    by_name = dict(files)
    drop, fbx_files, errors = set(), [], []
    for fname, content in files:
        if not fname.lower().endswith(".obj"):
            continue
        stem = fname[:-4]
        mtl = by_name.get(stem + ".mtl", "")
        try:
            obj_s = content if isinstance(content, str) else content.decode("utf-8", "replace")
            mtl_s = mtl if isinstance(mtl, str) else mtl.decode("utf-8", "replace")
            fbx_files.append((stem + ".fbx", obj_to_fbx_bytes(obj_s, mtl_s, stem)))
            drop.add(fname)
            drop.add(stem + ".mtl")
        except Exception as e:
            errors.append((stem, str(e)))
    kept = [(n, c) for n, c in files if n not in drop]
    return fbx_files + kept, len(fbx_files), errors


@app.get("/api/v2/item")
def item_v2():
    """Item/Bundle download - cloudscraper + format OBJ/GLTF/FBX (Faizdzn method).
    format=fbx is Catalog-only: it converts the OBJ+MTL package to FBX on the server.
    If the ID isn't a plain Asset, falls back to resolving it as a Bundle and
    packs every component asset into the same ZIP — components are fetched
    concurrently to stay well inside the serverless timeout window.
    Optional ?name= lets the frontend pass the name it already resolved
    (e.g. from /api/catalog/info) so it's guaranteed to match what the user saw."""
    aid = request.args.get("id","")
    fmt = request.args.get("format","gltf").lower()
    known_name = (request.args.get("name") or "").strip() or None
    if not aid: return jsonify({"error":"id required"}),400
    rl = check_rate_limit("item", limit=20, window_s=60)
    if rl: return rl
    try:
        file_id = int(aid)
        s = get_scraper()
        is_bundle = False
        is_image = False
        bundle_results = []
        pkg_incomplete = False   # a texture failed transiently -> don't let any cache keep this ZIP

        # Same content-based animation check as catalog_download_full(): catches a
        # raw Animation Asset ID directly (not part of a Bundle), which the
        # isAnimationBundle check further below never sees since that only fires
        # inside the Bundle-resolution fallback path. Without this, a plain
        # animation asset either silently produces an OBJ-less ZIP or a generic
        # "Gagal mengunduh item" error depending on which downstream branch it
        # happens to fall into -- neither tells the user what actually happened.
        try:
            _raw_check = fetch_asset_raw_bytes(str(file_id), s)
            _anim_chunks, _, _ = parse_chunks(_raw_check)
            _anim_type_map = parse_inst_chunks(_anim_chunks)
            _anim_found = detect_animation_classes(_anim_type_map)
        except Exception:
            _anim_found = None
        if _anim_found:
            return jsonify({
                "error": f"Asset {file_id} adalah asset animasi ({', '.join(_anim_found)} terdeteksi), bukan mesh 3D — "
                         "animasi cuma berisi data gerakan/tulang, tidak ada geometri untuk diekspor sebagai OBJ. "
                         "Coba tab 🎭 EMOTE / ANIMASI untuk download gerakannya (BVH/GLTF)."
            }), 422

        try:
            # Always fetch the real texture (e.g. the Roblox clothing/shirt template),
            # even for OBJ — the generated .mtl already references the texture filename
            # via map_Kd regardless of format, so skipping the fetch here just left OBJ
            # downloads pointing at a texture file that was never in the ZIP.
            item_name, safe_name, files = _fetch_asset_package(file_id, s, known_name=known_name, include_textures=True)
            pkg_incomplete = bool(getattr(files, "incomplete", False))
        except TransientFetchError as e:
            # Transient failure (rate limit, server error, timeout, pending 3D) -> 503, no fallback
            retry_after = e.retry_after or 5
            resp = jsonify({"error": str(e), "transient": True})
            resp.status_code = 503
            resp.headers["Retry-After"] = str(retry_after)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        except Exception as e:
            err = str(e)
            bundle = _resolve_bundle(file_id, s)
            if not bundle:
                # Bukan Bundle juga — coba sebagai aset gambar datar (mis. Avatar Background)
                try:
                    img_bytes, img_ctype, img_ext, _tint = _fetch_asset_image_bytes(file_id, s)
                    item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
                    safe_name_img = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)
                    files = [(f"{safe_name_img}.{img_ext}", img_bytes)]
                    is_image = True
                except Exception:
                    return jsonify({"error": f"Gagal mengunduh item: {err}"}), 502
            elif bundle.get("isAnimationBundle"):
                return jsonify({"error": f"'{bundle['name']}' adalah Animation Bundle (paket animasi), bukan mesh 3D. Animasi hanya berisi data gerakan/keyframe, tidak ada geometri untuk diekspor sebagai OBJ — jadi tidak bisa diunduh lewat fitur ini."}), 422
            elif not bundle["asset_ids"]:
                return jsonify({"error": f"Bundle '{bundle['name']}' tidak punya komponen Asset yang bisa diunduh."}), 502
            else:
                is_bundle = True
                item_name = known_name or bundle["name"]
                files = []
                with ThreadPoolExecutor(max_workers=min(BATCH_WORKERS, len(bundle["asset_ids"]))) as ex:
                    futs = {ex.submit(_fetch_asset_package, cid, s, None, True): cid for cid in bundle["asset_ids"]}
                    for fut in as_completed(futs):
                        cid = futs[fut]
                        try:
                            cname, csafe, cfiles = fut.result()
                            files.extend(cfiles)
                            if getattr(cfiles, "incomplete", False):
                                pkg_incomplete = True
                            bundle_results.append((cname, True, None))
                        except TransientFetchError as te:
                            # Transient failure in bundle component -> mark incomplete, don't cache
                            pkg_incomplete = True
                            bundle_results.append((f"Asset {cid}", False, str(te)))
                        except Exception as ce:
                            bundle_results.append((f"Asset {cid}", False, str(ce)))
                if not any(r[1] for r in bundle_results):
                    return jsonify({"error": f"Semua komponen bundle '{item_name}' gagal diunduh."}), 502

        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)

        fbx_errors = []
        if fmt == "fbx" and not is_image:
            files, fbx_ok, fbx_errors = _fbx_convert_package_files(files)
            if fbx_ok == 0:
                detail = "; ".join(f"{n}: {e}" for n, e in fbx_errors) or "tidak ada mesh"
                return jsonify({"error": f"Gagal membuat FBX — {detail}"}), 502

        if is_image:
            readme = (
                f"Item  : {item_name}\n"
                f"Tipe  : Aset gambar datar (mis. Avatar/Profile Background) — BUKAN mesh 3D.\n"
                f"Ini adalah gambar PNG biasa, bukan sesuatu yang bisa diimport sebagai OBJ ke\n"
                f"Nomad Sculpt/Prisma 3D/Blender. Buka saja file .png-nya langsung."
            )
        else:
            readme = f"Item  : {item_name}\nFormat: {fmt.upper()}\n"
            if is_bundle:
                readme += "\nBUNDLE — berisi beberapa komponen:\n" + "\n".join(
                    f"- {n}: {'OK' if ok2 else 'GAGAL - ' + str(e2)}" for n, ok2, e2 in bundle_results
                ) + "\n"
            if fmt == "fbx":
                readme += (
                    "\nFBX (mesh statis + texture, tanpa skeleton/animasi):\n"
                    "BLENDER:\n  File > Import > FBX (.fbx)\n"
                    "UNITY / UNREAL:\n  Drag file .fbx ke project — biarkan file .png di folder yang sama\n"
                )
                if fbx_errors:
                    readme += "\nGAGAL dikonversi ke FBX (dikembalikan sebagai OBJ+MTL):\n" + "\n".join(
                        f"- {n}: {e}" for n, e in fbx_errors) + "\n"
            else:
                readme += (
                    f"\nNOMAD SCULPT:\n  Files > Import > pilih file .obj\n"
                    f"PRISMA 3D:\n  + > Import > OBJ > pilih file .obj"
                )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            _write_package_to_zip(zf, None, files)
            zf.writestr("README.txt", readme)

        buf.seek(0)
        fname = f"{safe_name}_image.zip" if is_image else f"{safe_name}_{'gltf' if fmt=='gltf' else 'fbx' if fmt=='fbx' else 'obj'}.zip"
        resp = Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{fname}")})
        # Add X-Item-Kind header: "mesh" for real 3D items, "image" for flat images
        resp.headers["X-Item-Kind"] = "image" if is_image else "mesh"
        # An incomplete ZIP (a bundle component failed, or an FBX conversion fell back
        # to OBJ) must not be pinned in the Worker/CDN cache -- the next try may be whole.
        if (is_bundle and any(not r[1] for r in bundle_results)) or fbx_errors or pkg_incomplete:
            resp.headers["Cache-Control"] = "no-store"
        return resp
    except Exception as e: return handle_roblox_error(e, "catalog_item_download")

MAX_BATCH_ITEMS = 25

def _resolve_batch_entry(raw_id, known_name, s):
    """Worker function — runs in a thread. Resolves one entry (asset or bundle)
    entirely in memory (no zipfile I/O, which isn't thread-safe). Never raises;
    always returns a result dict describing what happened."""
    try:
        file_id = int(raw_id)
    except ValueError:
        return {"raw_id": raw_id, "kind": "invalid", "error": "ID tidak valid"}

    try:
        item_name, safe_name, files = _fetch_asset_package(file_id, s, known_name=known_name, include_textures=True)
        return {"raw_id": raw_id, "kind": "asset", "id": file_id, "name": item_name, "safe_name": safe_name, "files": files, "item_kind": "mesh"}
    except TransientFetchError as e:
        # Transient failure -> signal upstream to return 503
        return {"raw_id": raw_id, "kind": "transient", "id": file_id, "error": str(e), "retry_after": e.retry_after}
    except Exception as e:
        asset_err = str(e)

    bundle = _resolve_bundle(file_id, s)
    if not bundle or not bundle["asset_ids"]:
        # Bukan Bundle juga — coba sebagai aset gambar datar (mis. Avatar Background)
        try:
            img_bytes, img_ctype, img_ext, _tint = _fetch_asset_image_bytes(file_id, s)
            item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
            safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)
            return {"raw_id": raw_id, "kind": "image", "id": file_id, "name": item_name,
                    "safe_name": safe_name, "files": [(f"{safe_name}.{img_ext}", img_bytes)], "item_kind": "image"}
        except Exception:
            return {"raw_id": raw_id, "kind": "error", "id": file_id, "error": asset_err}

    bundle_display_name = known_name or bundle["name"]
    if bundle.get("isAnimationBundle"):
        return {"raw_id": raw_id, "kind": "error", "id": file_id,
                "error": f"'{bundle_display_name}' adalah Animation Bundle (paket animasi) — tidak punya mesh 3D, hanya data gerakan/keyframe. Tidak bisa diekspor sebagai OBJ."}

    comp_results = []
    # Bundles usually have only 2-5 components, so a small sequential loop within this
    # already-parallel worker is fine — avoids nested thread pools.
    for comp_id in bundle["asset_ids"]:
        try:
            cname, csafe, cfiles = _fetch_asset_package(comp_id, s, include_textures=True)
            comp_results.append({"name": cname, "files": cfiles, "ok": True})
        except Exception as ce:
            comp_results.append({"name": f"Asset {comp_id}", "files": [], "ok": False, "error": str(ce)})
    return {"raw_id": raw_id, "kind": "bundle", "id": file_id, "name": bundle_display_name, "components": comp_results}

@app.route("/api/v2/item-batch", methods=["GET","POST"])
def item_batch_v2():
    """Packed catalog download - multiple items (or bundles), ONE zip, each in its own folder.
    Always OBJ + MTL + PNG textures (real mesh via 3D thumbnail manifest). No GLTF conversion.
    If an ID isn't a plain Asset, it's resolved as a Bundle and its components are packed
    into a subfolder together.

    Entries are resolved CONCURRENTLY (up to BATCH_WORKERS at a time) since each one needs
    several sequential Roblox round-trips — doing 25 of those one-at-a-time risks blowing
    past the serverless function's timeout. ZIP writing itself stays single-threaded
    (zipfile isn't safe for concurrent writes), so fetching and writing are split into
    two phases: fetch-in-parallel, then write-in-order.

    Preferred: POST JSON {"items":[{"id":123,"name":"Exact Name","isBundle":false}, ...]}
    — names come from the frontend's earlier /api/catalog/info lookup (the Packed Catalog
    preview), so folder/file names are guaranteed to match exactly what the user saw,
    instead of re-resolving the name here.
    Legacy: GET ?ids=1,2,3 still works, resolving names server-side."""
    entries = []  # list of (id_str, known_name_or_None)
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        for it in (body.get("items") or []):
            iid = it.get("id")
            if iid is None: continue
            entries.append((str(iid), (it.get("name") or "").strip() or None))
    else:
        ids_param = request.args.get("ids","")
        for raw_id in [x.strip() for x in ids_param.split(",") if x.strip()]:
            entries.append((raw_id, None))

    if not entries: return jsonify({"error":"ids/items required"}),400
    if len(entries) > MAX_BATCH_ITEMS:
        return jsonify({"error":f"Maksimum {MAX_BATCH_ITEMS} item per batch."}),400

    rl = check_rate_limit("item-batch", limit=5, window_s=300)
    if rl: return rl

    try:
        s = get_scraper()

        # Phase 1: resolve every entry concurrently (network I/O only, no zip writes)
        results_by_raw_id = {}
        with ThreadPoolExecutor(max_workers=BATCH_WORKERS) as ex:
            futs = {ex.submit(_resolve_batch_entry, raw_id, known_name, s): raw_id for raw_id, known_name in entries}
            for fut in as_completed(futs):
                raw_id = futs[fut]
                try:
                    results_by_raw_id[raw_id] = fut.result()
                except Exception as e:
                    results_by_raw_id[raw_id] = {"raw_id": raw_id, "kind": "error", "error": str(e)}
        ordered_results = [results_by_raw_id[raw_id] for raw_id, _ in entries]

        # Check for any transient failures - if found, return 503
        transient_results = [r for r in ordered_results if r.get("kind") == "transient"]
        if transient_results:
            max_retry_after = max(r.get("retry_after", 5) for r in transient_results)
            resp = jsonify({
                "error": "Transient failure - some items still processing",
                "transient": True,
                "items": [r["raw_id"] for r in transient_results]
            })
            resp.status_code = 503
            resp.headers["Retry-After"] = str(max_retry_after)
            resp.headers["Cache-Control"] = "no-store"
            return resp

        # Phase 2: write everything into the ZIP in order, single-threaded
        buf = io.BytesIO()
        log_lines = []
        used_folders = set()

        def unique_folder(base):
            n = base; i = 2
            while n in used_folders: n = f"{base}_{i}"; i += 1
            used_folders.add(n)
            return n

        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            for res in ordered_results:
                if res["kind"] == "invalid":
                    log_lines.append(f"- {res['raw_id']}: GAGAL - {res['error']}")
                elif res["kind"] == "error":
                    log_lines.append(f"- ID {res['raw_id']}: GAGAL - {res['error']}")
                elif res["kind"] == "asset":
                    folder = unique_folder(f"{res['safe_name']}_{res['id']}")
                    _write_package_to_zip(zf, folder, res["files"])
                    log_lines.append(f"- {res['name']} (ID {res['id']}): OK -> {folder}/")
                elif res["kind"] == "image":
                    folder = unique_folder(f"{res['safe_name']}_{res['id']}_IMAGE")
                    _write_package_to_zip(zf, folder, res["files"])
                    log_lines.append(f"- {res['name']} (ID {res['id']}, gambar datar/Background — bukan mesh): OK -> {folder}/")
                elif res["kind"] == "bundle":
                    safe_bname = "".join(c if c.isalnum() or c in " _-" else "_" for c in res["name"]).strip() or str(res["id"])
                    folder = unique_folder(f"{safe_bname}_{res['id']}_BUNDLE")
                    any_ok = False
                    names_summary = []
                    for comp in res["components"]:
                        if comp["ok"]:
                            _write_package_to_zip(zf, folder, comp["files"])
                            names_summary.append(comp["name"])
                            any_ok = True
                        else:
                            names_summary.append(f"{comp['name']} (gagal)")
                    if any_ok:
                        log_lines.append(f"- {res['name']} (Bundle ID {res['id']}): OK -> {folder}/ [{', '.join(names_summary)}]")
                    else:
                        log_lines.append(f"- {res['name']} (Bundle ID {res['id']}): GAGAL - semua komponen gagal")

            zf.writestr("README.txt",
                "CATALOG PACKED DOWNLOAD\n" + "=" * 30 + "\n\n" +
                "\n".join(log_lines) +
                "\n\nSetiap item/bundle ada di folder sendiri (OBJ + MTL + texture PNG).\n\n"
                "NOMAD SCULPT:\n  Files > Import > buka folder item > pilih file .obj\n"
                "PRISMA 3D:\n  + > Import > OBJ > pilih file .obj di dalam folder item"
            )

        if not used_folders:
            return jsonify({"error":"Semua item gagal diproses."}),502

        buf.seek(0)
        fname = f"catalog_packed_{len(used_folders)}items.zip"
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{fname}")})
    except Exception as e: return handle_roblox_error(e, "catalog_item_batch_download")

def _resolve_image_batch_entry(raw_id, known_name, s):
    """Worker for the 2D Assets batch — fetches ONE flat image asset (Decal, Image,
    Face, GUI, Background, Texture) entirely in memory. No mesh/bundle fallback chain
    at all, unlike the Catalog batch — the whole point of this endpoint is the caller
    already knows it wants an image, so we skip straight to the image fetch."""
    try:
        file_id = int(raw_id)
    except ValueError:
        return {"raw_id": raw_id, "kind": "invalid", "error": "ID tidak valid"}
    try:
        item_name = known_name or _resolve_item_name(file_id, s) or str(file_id)
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in item_name).strip() or str(file_id)
        content, ctype, ext, _tint = _fetch_asset_image_bytes(file_id, s)
        return {"raw_id": raw_id, "kind": "image", "id": file_id, "name": item_name,
                "files": [(f"{safe_name}.{ext}", content)]}
    except Exception as e:
        return {"raw_id": raw_id, "kind": "error", "id": file_id, "error": str(e)}

@app.route("/api/v2/image-batch", methods=["POST"])
def image_batch_v2():
    """Packed 2D Assets download — many flat images (Decal/Image/Face/GUI/Background/
    Texture, any mix) fetched concurrently, packed into ONE zip. No mesh/bundle
    handling at all — for that, use /api/v2/item-batch instead.
    Body: {"items":[{"id":123,"name":"Exact Name"}, ...]}"""
    body = request.get_json(silent=True) or {}
    entries = []
    for it in (body.get("items") or []):
        iid = it.get("id")
        if iid is None: continue
        entries.append((str(iid), (it.get("name") or "").strip() or None))

    if not entries: return jsonify({"error":"items required"}),400
    if len(entries) > MAX_BATCH_ITEMS:
        return jsonify({"error":f"Maksimum {MAX_BATCH_ITEMS} item per batch."}),400

    rl = check_rate_limit("item-batch", limit=5, window_s=300)
    if rl: return rl

    try:
        s = get_scraper()
        results_by_raw_id = {}
        with ThreadPoolExecutor(max_workers=BATCH_WORKERS) as ex:
            futs = {ex.submit(_resolve_image_batch_entry, raw_id, known_name, s): raw_id for raw_id, known_name in entries}
            for fut in as_completed(futs):
                raw_id = futs[fut]
                try:
                    results_by_raw_id[raw_id] = fut.result()
                except Exception as e:
                    results_by_raw_id[raw_id] = {"raw_id": raw_id, "kind": "error", "error": str(e)}
        ordered_results = [results_by_raw_id[raw_id] for raw_id, _ in entries]

        buf = io.BytesIO()
        log_lines = []
        used_names = set()

        def unique_name(base):
            n = base; i = 2
            while n in used_names: n = f"{base}_{i}"; i += 1
            used_names.add(n)
            return n

        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            for res in ordered_results:
                if res["kind"] in ("invalid","error"):
                    log_lines.append(f"- ID {res['raw_id']}: GAGAL - {res.get('error','?')}")
                    continue
                fname, content = res["files"][0]
                stem, _, extpart = fname.rpartition(".")
                final = unique_name(f"{stem}_{res['id']}") + "." + extpart
                zf.writestr(final, content)
                log_lines.append(f"- {res['name']} (ID {res['id']}): OK -> {final}")

            zf.writestr("README.txt",
                "PACKED 2D ASSETS DOWNLOAD\n" + "=" * 30 + "\n\n" + "\n".join(log_lines)
            )

        if not used_names:
            return jsonify({"error":"Semua item gagal diproses."}),502

        buf.seek(0)
        fname = f"image2d_packed_{len(used_names)}items.zip"
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition":content_disposition(f"{fname}")})
    except Exception as e: return handle_roblox_error(e, "image_batch_download")

@app.get("/api/proxy/avatar-3d")
def proxy_avatar_3d():
    """Proxy endpoint - browser call ini, server fetch ke Roblox pakai cookie"""
    uid = request.args.get("uid","")
    if not uid: return jsonify({"error":"uid required"}),400
    try:
        h = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
            "Referer": "https://www.roblox.com/",
        }
        # Jangan kirim cookie ke thumbnail - menyebabkan 401
        with httpx.Client(timeout=15, follow_redirects=True) as c:
            r = c.get(f"https://thumbnails.roblox.com/v1/users/avatar-3d?userId={uid}", headers=h)
            if r.is_success: return jsonify(r.json()), r.status_code
        # Fallback allorigins
        proxy = f"https://api.allorigins.win/get?url=https://thumbnails.roblox.com/v1/users/avatar-3d?userId={uid}"
        with httpx.Client(timeout=15) as c:
            r = c.get(proxy)
            import json as _j
            return jsonify(_j.loads(r.json()["contents"])), 200
    except Exception as e:
        return safe_error(e)

# /api/proxy/fetch was removed: it relayed any *.roblox.com URL with the server's
# .ROBLOSECURITY cookie attached (an authenticated open proxy) and nothing used it.


@app.get("/api/audio/info")
def audio_info():
    aid = request.args.get("id","")
    if not aid: return jsonify({"error":"id required"}),400
    try:
        d = rget(f"https://economy.roblox.com/v2/assets/{aid}/details")
        if d.get("AssetTypeId") != 3:
            return jsonify({"error":"Bukan audio asset"}),400
        creator = d.get("Creator",{})
        return jsonify({
            "assetId": int(aid),
            "name": d.get("Name",""),
            "creator": creator.get("Name",""),
            "creatorId": creator.get("CreatorTargetId"),
            "creatorType": creator.get("CreatorType",""),
            "created": d.get("Created",""),
            "robloxUrl": f"https://www.roblox.com/library/{aid}"
        })
    except Exception as e: return safe_error(e)

@app.get("/api/audio/download")
def audio_download():
    aid = request.args.get("id","")
    if not aid: return jsonify({"error":"id required"}),400
    try:
        d = rget(f"https://economy.roblox.com/v2/assets/{aid}/details")
        if d.get("AssetTypeId") != 3:
            return jsonify({"error":"Bukan audio asset"}),400
        creator = d.get("Creator",{})
        name = d.get("Name", str(aid))
        safe = "".join(c if c.isalnum() or c in " _-" else "_" for c in name).strip()

        # Download audio
        import gzip
        s = get_scraper()
        r = s.get(f"https://assetdelivery.roblox.com/v1/asset/?id={aid}", timeout=30)
        raw = r.content
        try:
            raw = gzip.decompress(raw)
        except: pass

        # Build ZIP
        buf = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{safe}.ogg", raw)
            zf.writestr("INFO.txt",
                f"Audio: {name}\n"
                f"Asset ID: {aid}\n"
                f"Creator: {creator.get('Name','')}\n"
                f"Creator ID: {creator.get('CreatorTargetId','')}\n"
                f"Creator Type: {creator.get('CreatorType','')}\n"
                f"Roblox URL: https://www.roblox.com/library/{aid}\n"
            )
            zf.writestr("WARNING.txt",
                "⚠ COPYRIGHT WARNING\n"
                "====================\n"
                "This audio file may be protected by copyright.\n"
                "Only use audio you own or have permission to use.\n"
                "Do not redistribute without the creator's permission.\n"
                "The developer of this tool is not responsible for misuse.\n"
            )
        buf.seek(0)
        return Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{safe}_audio.zip")})
    except Exception as e: return handle_roblox_error(e, "audio_download")

# Railway / production WSGI entry point
application = app

@app.get("/api/audio/test")
def audio_test():
    return jsonify({"status":"audio ok"})

# ── Rust-based model parser integration (optional, additive) ───────
def _extract_asset_id_str(value):
    """Pull a numeric Roblox asset ID out of whatever string shape a Content/Ref
    property came through as from the Rust parser (e.g. 'rbxassetid://123',
    or a Rust Debug-formatted struct string) — same defensive regex approach
    already used elsewhere in this file for exactly this kind of inconsistency."""
    if not value: return None
    m = re.search(r"(\d{4,})", str(value))
    return m.group(1) if m else None

_PART_TYPE_BY_ENUM = {0: "Ball", 1: "Block", 2: "Cylinder"}  # Enum.PartType

def _parse_model_via_rust_service(raw_bytes):
    """POST raw .rbxm/.rbxmx bytes to the standalone Rust parser service and
    return its 'instances' list. Raises if the service isn't configured, is
    unreachable, or returns an error — callers should catch and fall back to
    the Python parser below."""
    if not MODEL_PARSER_URL:
        raise Exception("ROBLOX_MODEL_PARSER_URL tidak diset")
    r = requests.post(f"{MODEL_PARSER_URL}/api/parse_model", data=raw_bytes, timeout=25)
    r.raise_for_status()
    body = r.json()
    if "instances" not in body:
        raise Exception(body.get("error", "Response tidak valid dari parser service"))
    return body["instances"]

@app.get("/api/debug/cage-check")
def debug_cage_check():
    """TEMPORARY — the CAGES feature (_extract_wrap_layers) assumes Layered Clothing
    ships a "WrapLayer" instance with CageMeshId/ReferenceMeshId properties directly
    inside the item's own raw asset -- same assumption model_info() makes for
    textures, which IS correct there. This endpoint checks that same assumption for
    a specific item instead of guessing: every class name actually present in the
    raw asset (so we can see if it's not literally "WrapLayer", or isn't in this
    asset's RBXM at all), plus the full unfiltered properties of anything
    Wrap-related found, so if CageMeshId/ReferenceMeshId came through under a
    different key we can see that directly instead of it silently reading as None.
    Visit with ?id=<assetId>. Remove once the CAGES bug is understood."""
    aid = request.args.get("id", "91819948712906")  # College Jacket | Pink, confirmed Layered Clothing UGC
    result = {"MODEL_PARSER_URL_configured": bool(MODEL_PARSER_URL)}
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({**result, "ok": False, "reason": "id harus angka"}), 200
    try:
        s = get_scraper()
        try:
            raw = fetch_asset_raw_bytes(file_id, s, timeout=25)
            result["asset_bytes"] = len(raw)
            result["asset_first_16_bytes_hex"] = raw[:16].hex()
        except Exception as e:
            return jsonify({**result, "ok": False, "stage": "fetch_asset", "reason": str(e)}), 200

        try:
            instances = _parse_model_via_rust_service(raw)
            result["source"] = "rust"
        except Exception as e:
            instances = None
            result["rust_error"] = str(e)

        if instances is not None:
            from collections import Counter
            result["total_instances"] = len(instances)
            result["class_name_counts"] = dict(Counter(i.get("class_name") for i in instances))
            wrap_like = [i for i in instances if "wrap" in (i.get("class_name") or "").lower()]
            result["wrap_like_count"] = len(wrap_like)
            result["wrap_like_instances"] = [
                {"class_name": i.get("class_name"), "name": i.get("name"),
                 "referent": i.get("referent"), "parent_referent": i.get("parent_referent"),
                 "properties": i.get("properties")}
                for i in wrap_like
            ]
        else:
            result["source"] = "python_fallback"
            chunks, _, _ = parse_chunks(raw)
            type_map = parse_inst_chunks(chunks)
            from collections import Counter
            result["class_name_counts"] = dict(Counter(info["class_name"] for info in type_map.values()))
            wrap_tids = [tid for tid, info in type_map.items() if "wrap" in info["class_name"].lower()]
            result["wrap_like_class_names"] = [type_map[tid]["class_name"] for tid in wrap_tids]
            # The class instance itself being found doesn't mean CageMeshId/ReferenceMeshId
            # actually decoded -- decode_string_like_prop() silently returns None for any
            # dtype it doesn't recognize as string-like (by design, so it never feeds garbage
            # downstream). So list EVERY property name+dtype byte actually present for this
            # type_id, straight from the PROP chunks, instead of only checking the two names
            # _extract_wrap_layers() assumes -- this shows directly whether they exist under
            # those exact names, under different names, or with an unhandled dtype.
            all_props = []
            for name, body in chunks:
                if name != "PROP":
                    continue
                pos = 0
                tid = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
                if tid not in wrap_tids:
                    continue
                nl = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
                pname = body[pos:pos+nl].decode("utf-8", "replace"); pos += nl
                dtype = body[pos]; pos += 1
                all_props.append({
                    "type_id": tid, "prop_name": pname,
                    "dtype_hex": hex(dtype), "dtype_dec": dtype,
                    "known_string_type": dtype in (PROP_TYPE_STRING, PROP_TYPE_SHARED_STRING),
                    "raw_value_first_64_bytes_hex": body[pos:pos+64].hex(),
                })
            result["wrap_type_all_properties"] = all_props

        # Also run this through the REAL production function (with its cache) --
        # not just my from-scratch trace above -- so a stale cache entry or any
        # divergence between the two would show up directly instead of being masked.
        try:
            prod_layers = _get_wrap_layers(file_id, s)
            result["production_get_wrap_layers"] = prod_layers
            result["production_has_cages"] = bool(prod_layers)
        except Exception as e:
            result["production_get_wrap_layers_error"] = str(e)

        return jsonify({**result, "ok": True}), 200
    except Exception as e:
        return jsonify({**result, "ok": False, "stage": "unexpected", "reason": str(e)}), 200

@app.get("/api/debug/model-parser-check")
def debug_model_parser_check():
    """TEMPORARY — verify the standalone Rust parser service is actually being
    reached and working, since model_info() silently falls back to the old Python
    parser on ANY failure here — meaning a 422 in the app could be coming from
    either path with no way to tell from the outside. Visit this URL directly in a
    browser (phone-friendly) with ?id=<assetId>. Remove once confirmed working."""
    aid = request.args.get("id", "4446576906")  # defaults to the Noob NPC model we've been testing
    result = {"MODEL_PARSER_URL_configured": bool(MODEL_PARSER_URL), "MODEL_PARSER_URL": MODEL_PARSER_URL or None}
    try:
        file_id = int(aid)
    except ValueError:
        return jsonify({**result, "ok": False, "reason": "id harus angka"}), 200
    try:
        s = get_scraper()
        try:
            raw = fetch_asset_raw_bytes(file_id, s, timeout=25)
            result["asset_fetch_ok"] = True
            result["asset_bytes"] = len(raw)
            # Show exactly what came back — byte counts varying between calls for
            # the same asset ID suggests this might not be real file content at
            # all (an error page, a JSON indirection, etc.), so let's actually see it.
            result["asset_first_16_bytes_hex"] = raw[:16].hex()
            try:
                result["asset_preview_as_text"] = raw[:300].decode("utf-8", errors="replace")
            except Exception:
                result["asset_preview_as_text"] = None
        except Exception as e:
            return jsonify({**result, "ok": False, "stage": "fetch_asset", "reason": str(e)}), 200

        try:
            rust_url = f"{MODEL_PARSER_URL}/api/parse_model"
            r = requests.post(rust_url, data=raw, timeout=25)
            result["rust_http_status"] = r.status_code
            result["rust_url_tested"] = rust_url
            try:
                body = r.json()
            except Exception:
                return jsonify({**result, "ok": False, "stage": "rust_response_not_json", "raw_response_preview": r.text[:500]}), 200
            if "instances" not in body:
                return jsonify({**result, "ok": False, "stage": "rust_returned_error", "rust_body": body}), 200
            result["instance_count"] = len(body["instances"])
            result["sample_instance"] = body["instances"][0] if body["instances"] else None
            # The actual data we need this time: every Decal/SurfaceAppearance
            # instance's raw properties, unfiltered — so we can see exactly what
            # shape the texture reference comes through as, instead of guessing.
            result["texture_bearing_instances"] = [
                {"class_name": i["class_name"], "name": i["name"], "referent": i["referent"],
                 "parent_referent": i["parent_referent"], "properties": i["properties"]}
                for i in body["instances"] if i["class_name"] in (
                    "Decal", "SurfaceAppearance", "Texture",
                    # Classic clothing system — a completely different mechanism
                    # from Decal/SurfaceAppearance: paints a texture across the
                    # WHOLE body via a fixed UV template, not per-part at all.
                    # Wasn't checked before — the Bacon NPC's shirt/pants are the
                    # actual reason to add this.
                    "Shirt", "Pants", "ShirtGraphic",
                )
            ]
        except Exception as e:
            return jsonify({**result, "ok": False, "stage": "rust_service_unreachable", "reason": str(e)}), 200

        try:
            manifest = _manifest_from_rust_instances(body["instances"], file_id)
            result["manifest_supported"] = manifest.get("supported")
            result["manifest_reasons"] = manifest.get("reasons")
            result["manifest_total_parts"] = manifest.get("totalParts")
            # Show what textureId (if any) got resolved for every part, so we can
            # see whether resolution failed entirely vs. failed for a specific part.
            result["parts_texture_summary"] = [
                {"name": p.get("name"), "className": p.get("className"),
                 "textureId": p.get("textureId"), "textureIdType": p.get("textureIdType")}
                for p in manifest.get("parts", [])
            ]
        except Exception as e:
            return jsonify({**result, "ok": False, "stage": "manifest_conversion", "reason": str(e)}), 200

        return jsonify({**result, "ok": True}), 200
    except Exception as e:
        return jsonify({**result, "ok": False, "stage": "unexpected", "reason": str(e)}), 200

_ANIMATION_CLASSES = {"Animation", "AnimationController", "Humanoid", "Motor6D", "Motor", "AnimationTrack"}

def _manifest_from_rust_instances(instances, file_id):
    """Convert the Rust parser's flat instance list into the SAME manifest shape
    model_info() has always returned, so the frontend needs zero changes. This is
    also where the actual SurfaceAppearance fix lives: a MeshPart's texture now
    prefers its SurfaceAppearance child's ColorMap (the modern PBR material Roblox
    uses instead of a flat TextureID) when present, falling back to legacy
    TextureID otherwise — this is exactly the gap that caused the "blocky, no
    texture" results reported earlier."""
    by_referent = {inst["referent"]: inst for inst in instances}
    children_by_parent = {}
    for inst in instances:
        children_by_parent.setdefault(inst.get("parent_referent"), []).append(inst)

    def resolve_texture(part_referent):
        """Texture resolution priority: SurfaceAppearance (modern PBR) > Decal
        (classic face/logo texturing, e.g. a Noob's face) > caller falls back to
        legacy TextureID after this. Decal was a real gap — found while checking a
        real Noob NPC test render that came back correctly textureless-and-blocky
        for its arm (accurate — Parts have no texture) but was ALSO missing its
        face, which this fixes."""
        for child in children_by_parent.get(part_referent, []):
            if child["class_name"] == "SurfaceAppearance":
                props = child["properties"]
                for key in ("ColorMap", "NormalMap", "MetalnessMap", "RoughnessMap"):
                    aid = _extract_asset_id_str(props.get(key))
                    if aid: return aid, "SurfaceAppearance." + key
        for child in children_by_parent.get(part_referent, []):
            if child["class_name"] == "Decal":
                aid = _extract_asset_id_str(child["properties"].get("Texture"))
                if aid: return aid, "Decal.Texture"
        return None, None

    def special_mesh(part_referent):
        for child in children_by_parent.get(part_referent, []):
            if child["class_name"] in ("SpecialMesh", "FileMesh"):
                props = child["properties"]
                mesh_type_num = props.get("MeshType")
                mesh_type_names = {0:"Head",1:"Torso",2:"Wedge",3:"Prism",4:"Parallelogram",5:"FileMesh",6:"Brick",7:"Sphere",8:"Cylinder"}
                result = {
                    "meshId": _extract_asset_id_str(props.get("MeshId")),
                    "textureId": _extract_asset_id_str(props.get("TextureId")),
                }
                if isinstance(mesh_type_num, int) and mesh_type_num in mesh_type_names:
                    result["meshType"] = mesh_type_names[mesh_type_num]
                scale = props.get("Scale")
                if isinstance(scale, list) and len(scale) == 3:
                    result["scale"] = scale
                return result
        return None

    # Classic Shirt/Pants clothing system — confirmed via a real Bacon NPC test:
    # these are NOT attached to any specific body part at all, they sit as direct
    # children of the Model root and paint a texture across the WHOLE body using
    # a fixed UV template Roblox's client understands internally. We don't have
    # that template-remapping logic, so this is a pragmatic approximation (same
    # spirit as the Decal-on-a-box compromise): apply the Shirt texture to
    # torso/arm parts and the Pants texture to leg parts, name-based, without
    # trying to replicate the exact per-region template UV mapping. Imperfect,
    # but far better than the alternative of no texture at all.
    shirt_texture_id = pants_texture_id = None
    for inst in instances:
        if inst["class_name"] == "Shirt":
            shirt_texture_id = _extract_asset_id_str(inst["properties"].get("ShirtTemplate"))
        elif inst["class_name"] == "Pants":
            pants_texture_id = _extract_asset_id_str(inst["properties"].get("PantsTemplate"))

    # Exact R15 + R6 body part names only — NOT substring matching. Confirmed bug:
    # "Handle" (a tool/prop, not a body part at all) contains the substring "hand",
    # so a loose `"hand" in name_lower` check wrongly painted a bacon prop with the
    # shirt texture. Explicit names avoid this whole class of false-positive.
    _PANTS_PART_NAMES = {"leftupperleg","leftlowerleg","leftfoot","rightupperleg","rightlowerleg","rightfoot","leftleg","rightleg"}
    _SHIRT_PART_NAMES = {"uppertorso","lowertorso","torso","leftupperarm","leftlowerarm","lefthand","rightupperarm","rightlowerarm","righthand","leftarm","rightarm"}

    def clothing_texture_for(part_name):
        name_lower = (part_name or "").lower().replace(" ", "")
        if pants_texture_id and name_lower in _PANTS_PART_NAMES:
            return pants_texture_id, "Pants.PantsTemplate"
        if shirt_texture_id and name_lower in _SHIRT_PART_NAMES:
            return shirt_texture_id, "Shirt.ShirtTemplate"
        return None, None

    animation_classes_found = sorted({
        inst["class_name"] for inst in instances if inst["class_name"] in _ANIMATION_CLASSES
    })

    parts = []
    meshpart_count = part_count = union_count = 0
    for inst in instances:
        cn = inst["class_name"]
        props = inst["properties"]
        if cn not in ("MeshPart", "Part", "UnionOperation"):
            continue

        size = props.get("Size") or [1.0, 1.0, 1.0]
        cframe = props.get("CFrame")
        if isinstance(cframe, dict) and "position" in cframe:
            position = cframe["position"]
            orientation = cframe.get("orientation") or [[1,0,0],[0,1,0],[0,0,1]]
            rot_flat = [v for row in orientation for v in row]
            rotation = {"status": "decoded", "value": rot_flat, "rawRotationId": None}
        else:
            position = [0.0, 0.0, 0.0]
            rotation = {"status": "identity-fallback", "value": [1,0,0,0,1,0,0,0,1], "rawRotationId": None}

        color = props.get("Color3uint8") or props.get("Color3") or [163, 162, 165]
        if all(isinstance(c, float) and c <= 1.0 for c in color):
            color = [round(c * 255) for c in color]  # Color3 (0-1 float) -> 0-255

        # Never read before — every Part-class instance rendered as a solid opaque
        # box on the frontend regardless of this, including things like
        # HumanoidRootPart, which Roblox always sets to 1 (fully invisible) and
        # is never meant to be visible at all.
        transparency = props.get("Transparency")
        transparency = float(transparency) if isinstance(transparency, (int, float)) else 0.0

        part_dict = {
            "name": inst.get("name") or cn,
            "className": cn,
            "position": {"status": "decoded", "value": [round(float(v), 4) for v in position]},
            "size": {"status": "decoded", "value": [round(float(v), 4) for v in size]},
            "rotation": rotation,
            "color": {"status": "best-effort", "value": list(color)},
            "transparency": transparency,
        }

        if cn == "MeshPart":
            meshpart_count += 1
            mesh_id = _extract_asset_id_str(props.get("MeshId"))
            tex_id, tex_source = resolve_texture(inst["referent"])
            if not tex_id:
                tex_id = _extract_asset_id_str(props.get("TextureID"))
                tex_source = "TextureID" if tex_id else None
            if not tex_id:
                tex_id, tex_source = clothing_texture_for(inst.get("name"))
            part_dict["meshId"] = mesh_id
            part_dict["textureId"] = tex_id
            part_dict["textureIdType"] = tex_source
        elif cn == "Part":
            part_count += 1
            shape_enum = props.get("Shape")
            part_dict["shape"] = _PART_TYPE_BY_ENUM.get(shape_enum, "Block") if isinstance(shape_enum, int) else "Block"
            part_dict["meshId"] = None
            tex_id, tex_source = resolve_texture(inst["referent"])
            if not tex_id:
                tex_id = _extract_asset_id_str(props.get("TextureID"))
                tex_source = "TextureID" if tex_id else None
            if not tex_id:
                tex_id, tex_source = clothing_texture_for(inst.get("name"))
            part_dict["textureId"] = tex_id
            part_dict["textureIdType"] = tex_source
            part_dict["specialMesh"] = special_mesh(inst["referent"])
        elif cn == "UnionOperation":
            union_count += 1
            part_dict["meshId"] = None
            part_dict["textureId"] = None
            part_dict["unionAssetId"] = _extract_asset_id_str(props.get("AssetId"))

        parts.append(part_dict)

    total_parts_all = meshpart_count + part_count + union_count
    reasons = []
    if animation_classes_found:
        # Informational only, not a blocker — the Rust parser decodes real CFrame
        # rotation (unlike the old Python parser's identity-fallback), so a rigged
        # character now renders correctly in its default rest/T-pose instead of a
        # scattered pile of misplaced boxes. Surfaced to the frontend so it can
        # show a heads-up rather than pretending this is a fully-animated export.
        reasons.append(
            f"Asset ini berisi rig ({', '.join(animation_classes_found)}) — akan dirender dalam rest/T-pose "
            "default, bukan animasi aktif. Untuk avatar yang sedang dipakai user, coba fitur Avatar."
        )
    if total_parts_all > 500:
        reasons.append(f"Asset terlalu kompleks ({total_parts_all} parts, maksimum 500)")
    if total_parts_all == 0:
        reasons.append("Tidak ada MeshPart/Part/Union - asset ini mungkin bukan 3D Model (cek tipe asset)")
    supported = 0 < total_parts_all <= 500

    return {
        "assetId": file_id,
        "supported": supported,
        "reasons": reasons,
        "meshPartCount": meshpart_count,
        "partCount": part_count,
        "unionCount": union_count,
        "totalParts": total_parts_all,
        "parts": parts,
        "isAnimationAsset": bool(animation_classes_found),
        "animationClassesFound": animation_classes_found,
        "parserUsed": "rust-rbx-dom",
    }

@app.get("/api/v2/model/info")
def model_info():
    """Parse RBXM (Model assets from create.roblox.com), return manifest.
    Tries the standalone Rust/rbx-dom parser service first (proper SurfaceAppearance/
    PBR support — see /rust-model-parser) if ROBLOX_MODEL_PARSER_URL is configured;
    falls back to the Python parser below (which doesn't understand SurfaceAppearance)
    if that's not set up or fails for any reason. Either way the response shape is
    identical, so the frontend doesn't need to know which one ran."""
    aid = request.args.get("id", "")
    if not aid: return jsonify({"error": "id required"}), 400

    try:
        file_id = int(aid)
        s = get_scraper()
        try:
            data = fetch_asset_raw_bytes(file_id, s, timeout=25)
        except Exception as e:
            return jsonify({"error": f"Gagal download asset ({e})", "supported": False}), 502

        if MODEL_PARSER_URL:
            try:
                rust_instances = _parse_model_via_rust_service(data)
                return jsonify(_manifest_from_rust_instances(rust_instances, file_id))
            except Exception:
                pass  # fall through to the Python parser below

        # Detect format: XML (rbxmx) vs Binary (rbxm)
        is_xml = data[:20].lstrip().startswith(b'<roblox') and not data[:8] == b'<roblox!'

        if is_xml:
            try:
                parsed = parse_rbxmx(data)
            except Exception as e:
                return jsonify({"error": f"Gagal parse XML: {str(e)}", "supported": False}), 422
            # XML models (classic accessories) - return early with parsed data
            # parse_rbxmx already returns complete manifest with parts, meshIds, textureIds
            meshpart_count = parsed["meshPartCount"]
            part_count = parsed["partCount"]
            union_count = parsed["unionCount"]
            total_parts_all = meshpart_count + part_count + union_count
            animation_classes_found = parsed.get("animationClassesFound", [])

            reasons = []
            if animation_classes_found:
                reasons.append(
                    f"This is an animation asset ({', '.join(animation_classes_found)} detected), not a static model — "
                    "3D Model Assets can only render MeshPart/Part/Union. The rig embedded in this asset "
                    "is just a dummy used to preview the animation, so rendering it would just produce a scattered pile of boxes. "
                    "If this is a character, try the Avatar feature instead."
                )
            if total_parts_all > 100:
                reasons.append(f"Asset terlalu kompleks ({total_parts_all} parts, maksimum 100) — Cuh... itu terlalu banyak mesh, aku nggak sanggup handle itu 😅")
            if total_parts_all == 0 and not animation_classes_found:
                reasons.append("Tidak ada MeshPart/Part/Union - asset ini mungkin bukan 3D Model (cek tipe asset)")

            supported = (0 < total_parts_all <= 500) and not animation_classes_found

            return jsonify({
                "assetId": file_id,
                "supported": supported,
                "reasons": reasons,
                "meshPartCount": meshpart_count,
                "partCount": part_count,
                "unionCount": union_count,
                "totalParts": total_parts_all,
                "parts": parsed["parts"],
                "isAnimationAsset": bool(animation_classes_found),
                "animationClassesFound": animation_classes_found
            })
        else:
            try:
                chunks, num_types, num_instances = parse_chunks(data)
            except RBXMParseError as e:
                return jsonify({"error": str(e), "supported": False}), 422

            type_map = parse_inst_chunks(chunks)

            meshpart_tid = part_tid = union_tid = None
            for tid, info in type_map.items():
                cn = info["class_name"]
                if cn == "MeshPart": meshpart_tid = tid
                elif cn == "Part": part_tid = tid
                elif cn == "UnionOperation": union_tid = tid

            meshpart_count = type_map.get(meshpart_tid, {}).get("count", 0) if meshpart_tid is not None else 0
            part_count = type_map.get(part_tid, {}).get("count", 0) if part_tid is not None else 0
            union_count = type_map.get(union_tid, {}).get("count", 0) if union_tid is not None else 0
            total_parts = meshpart_count + part_count
            pre_parts = None
            shape_by_referent, specialmesh_by_part = decode_part_shapes_and_meshes(chunks, type_map)
            animation_classes_found = detect_animation_classes(type_map)

        total_parts_all = meshpart_count + part_count + union_count
        reasons = []
        if animation_classes_found:
            reasons.append(
                f"This is an animation asset ({', '.join(animation_classes_found)} detected), not a static model — "
                "3D Model Assets can only render MeshPart/Part/Union. The rig embedded in this asset "
                "is just a dummy used to preview the animation, so rendering it would just produce a scattered pile of boxes. "
                "If this is a character, try the Avatar feature instead."
            )
        if total_parts_all > 100:
            reasons.append(f"Asset terlalu kompleks ({total_parts_all} parts, maksimum 100) — Cuh... itu terlalu banyak mesh, aku nggak sanggup handle itu 😅")
        if total_parts_all == 0 and not animation_classes_found:
            reasons.append("Tidak ada MeshPart/Part/Union - asset ini mungkin bukan 3D Model (cek tipe asset)")

        supported = (0 < total_parts_all <= 500) and not animation_classes_found

        sstrings = parse_shared_strings(chunks)
        parts = []

        def decode_class(type_id, count, class_name):
            if type_id is None or count == 0:
                return
            referents = type_map[type_id]["referents"]
            _, size_raw = find_prop_chunk(chunks, type_id, "size")
            sizes = decode_vector3_array(size_raw, count) if size_raw else [(1.0,1.0,1.0)]*count

            _, cf_raw = find_prop_chunk(chunks, type_id, "CFrame")
            if cf_raw:
                positions, rotations = decode_cframe_full(cf_raw, count)
            else:
                positions, rotations = [(0.0,0.0,0.0)]*count, [{"status":"identity-fallback","value":[1,0,0,0,1,0,0,0,1],"rawRotationId":None}]*count

            _, name_raw = find_prop_chunk(chunks, type_id, "Name")
            names = decode_string_array(name_raw, count) if name_raw else [f"{class_name}{i}" for i in range(count)]

            _, color_raw = find_prop_chunk(chunks, type_id, "Color3uint8")
            colors = decode_color3uint8_array(color_raw, count) if color_raw else [(163,162,165)]*count

            mesh_ids = [None]*count
            texture_ids = [None]*count
            tex_dtype = None
            if class_name == "MeshPart":
                mesh_ids, _mesh_dtype = decode_string_like_prop(chunks, type_id, "MeshId", count, sstrings)
                texture_ids, tex_dtype = decode_string_like_prop(chunks, type_id, "TextureID", count, sstrings)

            for i in range(count):
                part_dict = {
                    "name": names[i],
                    "className": class_name,
                    "meshId": mesh_ids[i],
                    "position": {"status": "decoded", "value": [round(v,4) for v in positions[i]]},
                    "size": {"status": "decoded", "value": [round(v,4) for v in sizes[i]]},
                    "rotation": rotations[i],
                    "color": {"status": "best-effort", "value": list(colors[i])},
                    "textureId": texture_ids[i],
                    "textureIdType": tex_dtype
                }
                if class_name == "Part":
                    ref = referents[i]
                    part_dict["shape"] = shape_by_referent.get(ref, "Block")
                    part_dict["specialMesh"] = specialmesh_by_part.get(ref)
                parts.append(part_dict)

        decode_class(meshpart_tid, meshpart_count, "MeshPart")
        decode_class(part_tid, part_count, "Part")

        # Decode UnionOperation - ambil AssetId dan size/CFrame/color/name
        if union_tid is not None and union_count > 0:
            _, size_raw = find_prop_chunk(chunks, union_tid, "size")
            sizes = decode_vector3_array(size_raw, union_count) if size_raw else [(1.0,1.0,1.0)]*union_count

            _, cf_raw = find_prop_chunk(chunks, union_tid, "CFrame")
            if cf_raw:
                u_positions, u_rotations = decode_cframe_full(cf_raw, union_count)
            else:
                u_positions = [(0.0,0.0,0.0)]*union_count
                u_rotations = [{"status":"identity-fallback","value":[1,0,0,0,1,0,0,0,1],"rawRotationId":None}]*union_count

            _, name_raw = find_prop_chunk(chunks, union_tid, "Name")
            u_names = decode_string_array(name_raw, union_count) if name_raw else [f"Union{i}" for i in range(union_count)]

            _, color_raw = find_prop_chunk(chunks, union_tid, "Color3uint8")
            u_colors = decode_color3uint8_array(color_raw, union_count) if color_raw else [(163,162,165)]*union_count

            _, assetid_raw = find_prop_chunk(chunks, union_tid, "AssetId")
            if assetid_raw:
                u_asset_ids = decode_string_array(assetid_raw, union_count)
            else:
                u_asset_ids = [None]*union_count

            for i in range(union_count):
                # Extract numeric ID from URL like "https://www.roblox.com//asset/?id=123456"
                aid_raw = u_asset_ids[i] if u_asset_ids[i] else ""
                aid_match = re.search(r"(\d{4,})", aid_raw)
                asset_id_num = aid_match.group(1) if aid_match else None

                parts.append({
                    "name": u_names[i],
                    "className": "UnionOperation",
                    "meshId": None,
                    "textureId": None,
                    "unionAssetId": asset_id_num,
                    "position": {"status": "decoded", "value": [round(v,4) for v in u_positions[i]]},
                    "size": {"status": "decoded", "value": [round(v,4) for v in sizes[i]]},
                    "rotation": u_rotations[i],
                    "color": {"status": "best-effort", "value": list(u_colors[i])}
                })

        return jsonify({
            "assetId": file_id,
            "supported": supported,
            "reasons": reasons,
            "meshPartCount": meshpart_count,
            "partCount": part_count,
            "unionCount": union_count,
            "totalParts": total_parts_all,
            "parts": parts,
            "isAnimationAsset": bool(animation_classes_found),
            "animationClassesFound": animation_classes_found
        })

    except ValueError:
        return jsonify({"error": "id harus berupa angka"}), 400
    except Exception as e:
        return handle_roblox_error(e, "model_info")


@app.get("/api/v2/model/mesh")
def model_mesh():
    """Fetch raw .mesh by ID (dari MeshId di manifest model/info), convert ke OBJ.
    Dipanggil per-part dari browser saat assembly GLB untuk Model 3D create.roblox.com."""
    raw_id = request.args.get("meshId", "")
    if not raw_id:
        return jsonify({"error": "meshId required"}), 400

    # Extract numeric asset ID from rbxassetid://N, digits, roblox.com/asset/?id=N, assetdelivery.roblox.com/v1/asset/?id=N
    try:
        mesh_asset_id = extract_asset_id(raw_id)
    except ValueError as e:
        return jsonify({"error": "meshId tidak valid"}), 400

    try:
        s = get_scraper()
        try:
            raw = fetch_asset_raw_bytes(mesh_asset_id, s, timeout=25)
        except Exception as e:
            return jsonify({"error": f"Gagal download mesh ({e})"}), 502

        if not raw.startswith(b"version"):
            return jsonify({"error": "Bukan format .mesh yang dikenali"}), 422

        # Sniff version from header line
        version_header = raw[:16].decode("utf-8", errors="replace")
        mesh_version = "unknown"
        if "version 1." in version_header:
            mesh_version = "1.x"
        elif "version 2." in version_header:
            mesh_version = "2.x"
        elif "version 3." in version_header:
            mesh_version = "3.x"
        elif "version 4." in version_header:
            mesh_version = "4.x"
        elif "version 5." in version_header:
            mesh_version = "5.x"
        elif "version 6." in version_header:
            mesh_version = "6.x"
        elif "version 7." in version_header:
            mesh_version = "7.x"

        app.logger.info(f"Mesh {mesh_asset_id}: detected version {mesh_version} (header: {version_header.strip()})")

        # Handle v7 separately - return Draco bitstream for client-side WASM decode
        # ONLY when ?accept=draco is provided (opt-in for backward compatibility)
        if "version 7." in version_header:
            accept_draco = (request.args.get("accept", "").lower() == "draco")
            if not accept_draco:
                return jsonify({
                    "error_code": "unsupported_mesh_version",
                    "version": mesh_version
                }), 415
            v7_data = _parse_v7_draco_bitstream(raw)
            resp = jsonify({
                "meshAssetId": mesh_asset_id,
                "meshVersion": "7.00",
                "draco_bitstream_b64": v7_data['draco_bitstream_b64'],
                "draco_size": v7_data['draco_size'],
                "chunks_found": v7_data['chunks_found'],
            })
            resp.headers["X-Mesh-Version"] = mesh_version
            return resp

        mesh = parse_mesh(raw, name=f"mesh_{mesh_asset_id}")
        obj_text = mesh_to_obj(mesh, mtl_name=f"mesh_{mesh_asset_id}")

        resp = jsonify({
            "meshAssetId": mesh_asset_id,
            "vertexCount": len(mesh.vertices),
            "faceCount": len(mesh.faces),
            "meshVersion": mesh.version,
            "obj": obj_text
        })
        resp.headers["X-Mesh-Version"] = mesh_version
        return resp
    except ValueError as e:
        # Unsupported version or decode failure - return structured error without internal details
        status = 415 if "tidak dikenal" in str(e) or "unknown" in str(e).lower() else 422
        return jsonify({
            "error_code": "unsupported_mesh_version",
            "version": mesh_version
        }), status
    except Exception as e:
        return handle_roblox_error(e, "model_mesh")


@app.get("/api/v2/model/texture")
def model_texture():
    """Fetch texture image untuk MeshPart (dari TextureID di manifest). Proxy langsung sebagai binary image."""
    raw_id = request.args.get("textureId", "")
    if not raw_id:
        return jsonify({"error": "textureId required"}), 400
    m = re.search(r"(\d{4,})", raw_id)
    if not m:
        return jsonify({"error": "textureId tidak valid - tidak ada angka ID ditemukan"}), 400
    tex_asset_id = int(m.group(1))

    try:
        s = get_scraper()
        try:
            content = fetch_asset_raw_bytes(tex_asset_id, s, timeout=20)
        except Exception as e:
            return jsonify({"error": f"Gagal download texture ({e})"}), 502

        ctype = "image/png"
        if content[:2] == b"\xff\xd8":
            ctype = "image/jpeg"
        elif content[:8] == b"\x89PNG\r\n\x1a\n":
            ctype = "image/png"

        return Response(content, mimetype=ctype)
    except Exception as e:
        return handle_roblox_error(e, "model_texture")


@app.get("/api/v2/model/download")
def model_download():
    """Download raw .rbxm file langsung dari Roblox - no limit, no conversion.

    DISABLED BY DEFAULT. This relays the unmodified bytes of any Roblox asset ID
    (whatever that asset really is) as application/octet-stream from our domain.
    Third-party models can carry scripts that antivirus/Safe Browsing flags, which
    can get the domain marked as hosting harmful downloads. Set the env var
    MODEL_RBXM_DOWNLOAD=1 to turn it back on (and re-enable the button in index.html)."""
    if os.environ.get("MODEL_RBXM_DOWNLOAD") != "1":
        resp = jsonify({"error": "Download RBXM sementara dinonaktifkan. / RBXM download is temporarily disabled."})
        resp.status_code = 410
        resp.headers["Cache-Control"] = "no-store"
        return resp
    aid = request.args.get("id", "")
    if not aid:
        return jsonify({"error": "id required"}), 400

    m = re.search(r"(\d{5,})", aid)
    if not m:
        return jsonify({"error": "id tidak valid"}), 400
    asset_id = int(m.group(1))

    try:
        s = get_scraper()
        try:
            content = fetch_asset_raw_bytes(asset_id, s, timeout=30)
        except Exception as e:
            return jsonify({"error": f"Gagal download asset ({e})"}), 502

        if not content:
            return jsonify({"error": "File kosong"}), 502

        return Response(
            content,
            mimetype="application/octet-stream",
            headers={
                "Content-Disposition": content_disposition(f"{asset_id}.rbxm"),
                "Content-Length": str(len(content))
            }
        )
    except Exception as e:
        return handle_roblox_error(e, "model_download")


@app.post("/api/v2/model/convert")
def model_convert():
    """Parse uploaded .rbxm file dan return manifest (sama seperti model/info tapi dari upload, bukan fetch Roblox).
    Tidak butuh cookie/scraper - file di-upload langsung oleh user."""
    if 'file' not in request.files:
        return jsonify({"error": "Tidak ada file yang di-upload"}), 400

    f = request.files['file']
    if not f.filename:
        return jsonify({"error": "Nama file kosong"}), 400
    if not f.filename.lower().endswith(('.rbxm', '.rbxmx')):
        return jsonify({"error": "Hanya file .rbxm yang didukung"}), 400

    try:
        data = f.read()
        if len(data) == 0:
            return jsonify({"error": "File kosong"}), 400
        if len(data) > 50 * 1024 * 1024:  # 50MB max
            return jsonify({"error": "File terlalu besar (maks 50MB)"}), 400

        # Auto-detect format: XML (.rbxmx) vs Binary (.rbxm)
        is_xml = data[:20].lstrip().startswith(b'<roblox') and data[:8] != b'<roblox!'

        pre_parts = None
        if is_xml:
            try:
                parsed = parse_rbxmx(data)
                meshpart_count = parsed["meshPartCount"]
                part_count = parsed["partCount"]
                union_count = parsed["unionCount"]
                total_parts = meshpart_count + part_count
                pre_parts = parsed["parts"]
                animation_classes_found = parsed.get("animationClassesFound", [])
            except Exception as e:
                return jsonify({"error": f"Gagal parse XML: {str(e)}", "supported": False}), 422
        else:
            try:
                chunks, num_types, num_instances = parse_chunks(data)
            except RBXMParseError as e:
                return jsonify({"error": str(e), "supported": False}), 422

            type_map = parse_inst_chunks(chunks)

            meshpart_tid = part_tid = union_tid = None
            for tid, info in type_map.items():
                cn = info["class_name"]
                if cn == "MeshPart": meshpart_tid = tid
                elif cn == "Part": part_tid = tid
                elif cn == "UnionOperation": union_tid = tid

            meshpart_count = type_map.get(meshpart_tid, {}).get("count", 0) if meshpart_tid is not None else 0
            part_count = type_map.get(part_tid, {}).get("count", 0) if part_tid is not None else 0
            union_count = type_map.get(union_tid, {}).get("count", 0) if union_tid is not None else 0
            total_parts = meshpart_count + part_count
            animation_classes_found = detect_animation_classes(type_map)

        total_parts_all = meshpart_count + part_count + union_count
        reasons = []
        if animation_classes_found:
            reasons.append(
                f"This is an animation asset ({', '.join(animation_classes_found)} detected), not a static model — "
                "3D Model Assets can only render MeshPart/Part/Union. The rig embedded in this asset "
                "is just a dummy used to preview the animation, so rendering it would just produce a scattered pile of boxes. "
                "If this is a character, try the Avatar feature instead."
            )
        if total_parts_all > 100:
            reasons.append(f"Asset terlalu kompleks ({total_parts_all} parts, maksimum 100) — Cuh... itu terlalu banyak mesh, aku nggak sanggup handle itu 😅")
        if total_parts_all == 0 and not animation_classes_found:
            reasons.append("Tidak ada MeshPart/Part/Union ditemukan")

        supported = (0 < total_parts_all <= 500) and not animation_classes_found

        sstrings = parse_shared_strings(chunks) if pre_parts is None else []
        if pre_parts is None:
            shape_by_referent, specialmesh_by_part = decode_part_shapes_and_meshes(chunks, type_map)
        else:
            shape_by_referent, specialmesh_by_part = {}, {}
        parts = []

        def decode_class(type_id, count, class_name):
            if type_id is None or count == 0:
                return
            referents = type_map[type_id]["referents"]
            _, size_raw = find_prop_chunk(chunks, type_id, "size")
            sizes = decode_vector3_array(size_raw, count) if size_raw else [(1.0,1.0,1.0)]*count

            _, cf_raw = find_prop_chunk(chunks, type_id, "CFrame")
            if cf_raw:
                positions, rotations = decode_cframe_full(cf_raw, count)
            else:
                positions = [(0.0,0.0,0.0)]*count
                rotations = [{"status":"identity-fallback","value":[1,0,0,0,1,0,0,0,1],"rawRotationId":None}]*count

            _, name_raw = find_prop_chunk(chunks, type_id, "Name")
            names = decode_string_array(name_raw, count) if name_raw else [f"{class_name}{i}" for i in range(count)]

            _, color_raw = find_prop_chunk(chunks, type_id, "Color3uint8")
            colors = decode_color3uint8_array(color_raw, count) if color_raw else [(163,162,165)]*count

            mesh_ids = [None]*count
            texture_ids = [None]*count
            tex_dtype = None
            if class_name == "MeshPart":
                mesh_ids, _mesh_dtype = decode_string_like_prop(chunks, type_id, "MeshId", count, sstrings)
                texture_ids, tex_dtype = decode_string_like_prop(chunks, type_id, "TextureID", count, sstrings)

            for i in range(count):
                part_dict = {
                    "name": names[i],
                    "className": class_name,
                    "meshId": mesh_ids[i],
                    "textureId": texture_ids[i],
                    "textureIdType": tex_dtype,
                    "position": {"status": "decoded", "value": [round(v,4) for v in positions[i]]},
                    "size": {"status": "decoded", "value": [round(v,4) for v in sizes[i]]},
                    "rotation": rotations[i],
                    "color": {"status": "best-effort", "value": list(colors[i])}
                }
                if class_name == "Part":
                    ref = referents[i]
                    part_dict["shape"] = shape_by_referent.get(ref, "Block")
                    part_dict["specialMesh"] = specialmesh_by_part.get(ref)
                parts.append(part_dict)

        if pre_parts is not None:
            parts = pre_parts
        else:
            decode_class(meshpart_tid, meshpart_count, "MeshPart")
            decode_class(part_tid, part_count, "Part")

            if union_tid is not None and union_count > 0:
                _, size_raw = find_prop_chunk(chunks, union_tid, "size")
                sizes = decode_vector3_array(size_raw, union_count) if size_raw else [(1.0,1.0,1.0)]*union_count

                _, cf_raw = find_prop_chunk(chunks, union_tid, "CFrame")
                if cf_raw:
                    u_positions, u_rotations = decode_cframe_full(cf_raw, union_count)
                else:
                    u_positions = [(0.0,0.0,0.0)]*union_count
                    u_rotations = [{"status":"identity-fallback","value":[1,0,0,0,1,0,0,0,1],"rawRotationId":None}]*union_count

                _, name_raw = find_prop_chunk(chunks, union_tid, "Name")
                u_names = decode_string_array(name_raw, union_count) if name_raw else [f"Union{i}" for i in range(union_count)]

                _, color_raw = find_prop_chunk(chunks, union_tid, "Color3uint8")
                u_colors = decode_color3uint8_array(color_raw, union_count) if color_raw else [(163,162,165)]*union_count

                _, assetid_raw = find_prop_chunk(chunks, union_tid, "AssetId")
                if assetid_raw:
                    u_asset_ids = decode_string_array(assetid_raw, union_count)
                else:
                    u_asset_ids = [None]*union_count

                for i in range(union_count):
                    aid_raw = u_asset_ids[i] if u_asset_ids[i] else ""
                    aid_match = re.search(r"(\d{4,})", aid_raw)
                    asset_id_num = aid_match.group(1) if aid_match else None
                    parts.append({
                        "name": u_names[i],
                        "className": "UnionOperation",
                        "meshId": None,
                        "textureId": None,
                        "unionAssetId": asset_id_num,
                        "position": {"status": "decoded", "value": [round(v,4) for v in u_positions[i]]},
                        "size": {"status": "decoded", "value": [round(v,4) for v in sizes[i]]},
                        "rotation": u_rotations[i],
                        "color": {"status": "best-effort", "value": list(u_colors[i])}
                    })

        return jsonify({
            "assetId": f.filename.replace('.rbxm','').replace('.rbxmx',''),
            "filename": f.filename,
            "fileSize": len(data),
            "supported": supported,
            "reasons": reasons,
            "meshPartCount": meshpart_count,
            "partCount": part_count,
            "unionCount": union_count,
            "totalParts": total_parts_all,
            "parts": parts,
            "isAnimationAsset": bool(animation_classes_found),
            "animationClassesFound": animation_classes_found
        })

    except Exception as e:
        return safe_error(e)


@app.get("/api/v2/model/mesh-union")
def model_mesh_union():
    """Fetch dan decode geometry Union/CSG dari AssetId (nested RBXM + CSGMDL).
    Dipanggil per-UnionOperation dari browser saat assembly GLB."""
    raw_id = request.args.get("assetId", "")
    if not raw_id:
        return jsonify({"error": "assetId required"}), 400

    # Extract numeric asset ID from rbxassetid://N, digits, roblox.com/asset/?id=N, assetdelivery.roblox.com/v1/asset/?id=N
    try:
        asset_id = extract_asset_id(raw_id)
    except ValueError as e:
        return jsonify({"error": "assetId tidak valid"}), 400

    try:
        s = get_scraper()
        # Fetch nested RBXM (PartOperationAsset)
        try:
            rbxm_data = fetch_asset_raw_bytes(asset_id, s, timeout=25)
        except Exception as e:
            return jsonify({"error": f"Gagal fetch Union asset ({e})"}), 502

        # Parse nested RBXM
        try:
            nested_chunks, _, _ = parse_chunks(rbxm_data)
        except RBXMParseError as e:
            return jsonify({"error": f"Gagal parse nested RBXM: {str(e)}"}), 422

        # Cari PartOperationAsset INST
        nested_type_map = parse_inst_chunks(nested_chunks)
        poa_tid = next((tid for tid, info in nested_type_map.items()
                       if info["class_name"] == "PartOperationAsset"), None)
        if poa_tid is None:
            return jsonify({"error": "PartOperationAsset tidak ditemukan di nested RBXM"}), 422

        # Ambil MeshData property
        _, meshdata_raw = find_prop_chunk(nested_chunks, poa_tid, "MeshData")
        if meshdata_raw is None:
            return jsonify({"error": "MeshData property tidak ditemukan"}), 422

        # Baca raw bytes langsung (MeshData adalah binary, bukan UTF-8 string)
        pos = 0
        sl = struct.unpack("<I", meshdata_raw[pos:pos+4])[0]; pos += 4
        mesh_bytes = meshdata_raw[pos:pos+sl]

        if not mesh_bytes:
            return jsonify({"error": "MeshData kosong"}), 422

        # Parse CSGMDL
        try:
            mesh_data = parse_csgmdl(mesh_bytes)
        except ValueError as e:
            # Unsupported CSGMDL version or decode failure - return structured error without internal details
            status = 415 if "tidak dikenal" in str(e) or "unknown" in str(e).lower() else 422
            # Sniff version from magic for error response
            magic = mesh_bytes[:10] if len(mesh_bytes) >= 10 else b""
            version_str = "unknown"
            if magic == b"\x15\x7d\x29\x15\x75\x6c\x35\x04\x34\x69":
                version_str = "CSGMDL V5"
            elif magic == b"\x15\x7d\x29\x15\x75\x6c\x34\x04\x34\x69":
                version_str = "CSGMDL V4"
            elif magic == b"\x15\x7d\x29\x15\x75\x6c\x32\x04\x34\x69":
                version_str = "CSGMDL V2"
            return jsonify({
                "error_code": "unsupported_mesh_version",
                "version": version_str
            }), status

        # Sniff CSGMDL version from magic
        csgmdl_version = mesh_data["version"]
        if csgmdl_version == "V5":
            version_str = "CSGMDL V5"
        elif csgmdl_version == "V4":
            version_str = "CSGMDL V4"
        elif csgmdl_version == "V2":
            version_str = "CSGMDL V2"
        else:
            version_str = csgmdl_version

        app.logger.info(f"Union {asset_id}: detected CSGMDL version {version_str}")

        obj_text = csgmdl_to_obj(mesh_data, name=f"union_{asset_id}")

        resp = jsonify({
            "assetId": asset_id,
            "csgmdlVersion": mesh_data["version"],
            "vertexCount": mesh_data["vertex_count"],
            "faceCount": mesh_data["face_count"],
            "obj": obj_text
        })
        resp.headers["X-Mesh-Version"] = version_str
        return resp
    except Exception as e:
        return handle_roblox_error(e, "model_mesh_union")


@app.get("/privacy")
def privacy_page():
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)) + "/../", "privacy.html")

@app.get("/about")
def about_page():
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)) + "/../", "about.html")

@app.get("/terms")
def terms_page():
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)) + "/../", "terms.html")

@app.get("/uv-checker")
@app.get("/UV-Checker")
@app.get("/uvchecker")
def uv_checker_page():
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)) + "/../", "uv-checker.html")


SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")

def get_maintenance_state():
    try:
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/app_state",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}"
            },
            params={"key": "eq.maintenance_mode", "select": "value"},
            timeout=5
        )
        data = r.json()
        if data and len(data) > 0:
            return data[0].get("value", False)
        return False
    except Exception as e:
        print(f"Error getting maintenance state: {e}")
        return False

def set_maintenance_state(active):
    try:
        requests.patch(
            f"{SUPABASE_URL}/rest/v1/app_state",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": "application/json"
            },
            params={"key": "eq.maintenance_mode"},
            json={"value": active},
            timeout=5
        )
    except Exception as e:
        print(f"Error setting maintenance state: {e}")

@app.get("/api/maintenance/status")
def maintenance_status():
    return jsonify({"active": get_maintenance_state()})

@app.post("/api/maintenance/toggle")
def maintenance_toggle():
    data = request.get_json(force=True, silent=True) or {}
    password = data.get("password", "")
    admin_password = os.environ.get("MAINTENANCE_ADMIN_PASSWORD", "")
    if not admin_password or not secrets.compare_digest(password, admin_password):
        return jsonify({"error": "Invalid password"}), 403
    new_state = not get_maintenance_state()
    set_maintenance_state(new_state)
    return jsonify({"active": new_state})

# ── CUSTOM CATALOG (saved, shareable catalogs) ──────────────────────
# A user builds a list of Roblox items, saves it, and gets a share code. Anyone
# with the code of a PUBLIC catalog can load and download it; a PRIVATE one only
# loads for its creator. The creator is identified by their Roblox user ID,
# verified server-side through Roblox OAuth (the Bearer token the site sends) --
# the client can never just claim to be someone.
#
# Storage is the Supabase table `custom_catalogs` (see custom_catalogs.sql). Row
# Level Security is on with no policies, so only this backend can touch it, and it
# must use the service_role key: set SUPABASE_SERVICE_KEY (falls back to
# SUPABASE_KEY, which only works if that key bypasses RLS).
#
# Only IDs, item types and names are stored -- never tokens, never 3D files.
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

# ── API KEY CONFIG ───────────────────────────────────────────────────
# Supabase client for API keys — uses existing service role key mechanism
# (SUPABASE_SERVICE_KEY falls back to SUPABASE_KEY, which is already RLS-bypassing in Vercel)
_API_KEY_SUPABASE_KEY = SUPABASE_SERVICE_KEY or SUPABASE_KEY
API_KEY_SUPABASE: Client = None
if SUPABASE_URL and _API_KEY_SUPABASE_KEY:
    API_KEY_SUPABASE = create_client(SUPABASE_URL, _API_KEY_SUPABASE_KEY)

# API Key format constants
API_KEY_PREFIX = "rbx3d"
API_KEY_PREFIX_LEN = 8       # chars shown in key_prefix column (8 chars from token_urlsafe)
API_KEY_RANDOM_BYTES = 32    # entropy for the secret portion (32 bytes = 256 bits)

# In-memory rate limit buckets for API keys (per container, resets on cold start)
_api_key_rate_buckets = {}

# ── API KEY VALIDATION HELPERS ────────────────────────────────────────
# Strict allowlist/digits-only validation for all params reaching Supabase
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_HEX8_RE = re.compile(r"^[A-Za-z0-9_-]{8}$")  # token_urlsafe produces A-Za-z0-9_- chars
_DIGITS_RE = re.compile(r"^\d+$")
_VALID_SCOPES = frozenset({"catalog", "avatar"})  # admin scope NOT allowed for users

def _validate_key_prefix(prefix: str) -> bool:
    """key_prefix must be exactly 8 URL-safe chars (from token_urlsafe)."""
    return bool(_HEX8_RE.fullmatch(prefix))

def _validate_key_id(key_id: str) -> bool:
    """key_id must be valid UUID."""
    return bool(_UUID_RE.fullmatch(key_id))

def _validate_user_id(user_id: str) -> bool:
    """user_id must be digits only (Roblox user ID)."""
    return bool(_DIGITS_RE.fullmatch(user_id))

def _validate_scopes(scopes: list) -> bool:
    """All scopes must be from allowlist."""
    if not isinstance(scopes, list):
        return False
    return all(s in _VALID_SCOPES for s in scopes)

_CC_ALPHABET     = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no I, L, O, 0, 1: easy to read out and type
_CC_CODE_RE      = re.compile(r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
_CC_MAX_CATALOGS = 20      # per Roblox account
_CC_MAX_ITEMS    = 50      # per catalog
_CC_MAX_NAME     = 40

def _cc_db_ready():
    return bool(SUPABASE_URL and (SUPABASE_SERVICE_KEY or SUPABASE_KEY))

def _cc_headers(prefer=None):
    key = SUPABASE_SERVICE_KEY or SUPABASE_KEY
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer: h["Prefer"] = prefer
    return h

def _cc_url():
    return f"{SUPABASE_URL}/rest/v1/custom_catalogs"

def _cc_json(obj, status=200):
    # Private catalogs and per-user lists: never let a cache keep them.
    resp = jsonify(obj); resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp

def _cc_err(message, status, code=None):
    body = {"error": message}
    if code: body["code"] = code
    return _cc_json(body, status)

def _cc_norm_code(raw):
    c = re.sub(r"[^A-Za-z0-9]", "", raw or "").upper()
    if len(c) != 8: return None
    c = c[:4] + "-" + c[4:]
    return c if _CC_CODE_RE.match(c) else None

def _cc_new_code():
    a = "".join(secrets.choice(_CC_ALPHABET) for _ in range(8))
    return a[:4] + "-" + a[4:]

def _cc_clean_name(raw):
    if not isinstance(raw, str): return None, "Nama katalog wajib diisi."
    name = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", "", raw)).strip()
    if not name: return None, "Nama katalog wajib diisi."
    if len(name) > _CC_MAX_NAME: return None, f"Nama katalog maksimal {_CC_MAX_NAME} karakter."
    return name, None

def _cc_clean_items(raw):
    if not isinstance(raw, list): return None, "items harus berupa daftar."
    out, seen = [], set()
    for it in raw:
        if not isinstance(it, dict): return None, "Ada item yang tidak valid."
        rid = it.get("id")
        if isinstance(rid, bool) or not (isinstance(rid, int) or (isinstance(rid, str) and rid.isdigit())):
            return None, "Ada ID item yang tidak valid."
        iid = int(rid)
        if not (0 < iid < 2**53): return None, "Ada ID item yang tidak valid."
        itype = it.get("itemType", "Asset")
        if itype not in ("Asset", "Bundle"): return None, "itemType harus Asset atau Bundle."
        if (itype, iid) in seen: continue
        seen.add((itype, iid))
        nm = it.get("name", "")
        nm = re.sub(r"[\x00-\x1f\x7f]", "", nm if isinstance(nm, str) else "").strip()[:100]
        out.append({"id": iid, "itemType": itype, "name": nm})
    if not out: return None, "Katalog harus punya minimal 1 item."
    if len(out) > _CC_MAX_ITEMS: return None, f"Maksimal {_CC_MAX_ITEMS} item per katalog."
    return out, None

def _cc_auth():
    """Verify Flask session cookie -> (user, error_response)
    where user = {"id": "<roblox user id>", "name": "<username>"}."""
    # CSRF/Origin check on state-changing methods
    if request.method in ("POST", "PUT", "DELETE"):
        origin = request.headers.get("Origin", "")
        sec_fetch_site = request.headers.get("Sec-Fetch-Site", "")
        # Allow same-origin (no Origin header) or explicit same-site
        same_origin = not origin or sec_fetch_site == "same-origin"
        if not same_origin:
            allowed = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "https://getrbx3d.qzz.io").split(",") if o.strip()]
            if origin not in allowed:
                host = request.headers.get("Host", "")
                # Log without cookies/secrets
                print(f"[custom-catalog] Origin check failed: Origin={origin!r} Host={host!r} Sec-Fetch-Site={sec_fetch_site!r} Allowed={allowed!r}")
                return None, _cc_err("Invalid origin.", 403, "invalid_origin")

    user_id, err = get_current_user_id()
    if err:
        return None, _cc_err("Login Roblox diperlukan untuk ini.", 401, "session_expired")

    # Fetch username for display (cached via get_current_user_id doesn't have it)
    # We can get it from session directly
    user = session.get("user", {})
    username = user.get("username") or user.get("display_name") or "Roblox user"
    return {"id": user_id, "name": username}, None

def _cc_public(row, viewer_id):
    """What other people may see. owner_id is deliberately never included."""
    return {
        "code": row["code"], "name": row["name"], "visibility": row["visibility"],
        "ownerName": row.get("owner_name", ""), "items": row["items"],
        "createdAt": row.get("created_at"), "updatedAt": row.get("updated_at"),
        "isOwner": viewer_id is not None and row.get("owner_id") == viewer_id,
    }

def _cc_unavailable():
    return _cc_err("Custom Catalog belum aktif di server ini (database belum dikonfigurasi).", 503, "not_configured")

_CC_NOT_FOUND = "Kode tidak ditemukan. Kalau ini katalog privat milikmu, login dulu."

@app.post("/api/custom-catalog")
def cc_create():
    rl = check_rate_limit("cc_write", limit=20, window_s=60)
    if rl: return rl
    if not _cc_db_ready(): return _cc_unavailable()
    user, err = _cc_auth()
    if err: return err
    body = request.get_json(silent=True)
    if not isinstance(body, dict): return _cc_err("Body harus berupa JSON.", 400)
    name, e = _cc_clean_name(body.get("name"))
    if e: return _cc_err(e, 400)
    vis = body.get("visibility", "private")
    if vis not in ("public", "private"): return _cc_err("visibility harus public atau private.", 400)
    items, e = _cc_clean_items(body.get("items"))
    if e: return _cc_err(e, 400)
    try:
        r = requests.get(_cc_url(), headers=_cc_headers(),
                         params={"owner_id": f"eq.{user['id']}", "select": "code"}, timeout=10)
        if r.status_code != 200: raise RuntimeError(f"supabase list HTTP {r.status_code}: {r.text[:200]}")
        if len(r.json()) >= _CC_MAX_CATALOGS:
            return _cc_err(f"Batas {_CC_MAX_CATALOGS} katalog per akun tercapai. Hapus salah satu dulu.", 409, "limit_reached")
        for _ in range(6):                      # retry if a random code collides
            row = {"code": _cc_new_code(), "owner_id": user["id"], "owner_name": user["name"],
                   "name": name, "visibility": vis, "items": items}
            r = requests.post(_cc_url(), headers=_cc_headers("return=representation"), json=row, timeout=10)
            if r.status_code in (200, 201):
                return _cc_json(_cc_public(r.json()[0], user["id"]), 201)
            if r.status_code == 409: continue
            raise RuntimeError(f"supabase insert HTTP {r.status_code}: {r.text[:200]}")
        return _cc_err("Gagal membuat kode unik. Coba lagi.", 503)
    except Exception as e:
        return safe_error(e)

@app.get("/api/custom-catalogs")
def cc_list_mine():
    rl = check_rate_limit("cc_read", limit=60, window_s=60)
    if rl: return rl
    if not _cc_db_ready(): return _cc_unavailable()
    user, err = _cc_auth()
    if err: return err
    try:
        r = requests.get(_cc_url(), headers=_cc_headers(),
                         params={"owner_id": f"eq.{user['id']}", "select": "*", "order": "updated_at.desc"}, timeout=10)
        if r.status_code != 200: raise RuntimeError(f"supabase list HTTP {r.status_code}: {r.text[:200]}")
        return _cc_json({"catalogs": [_cc_public(row, user["id"]) for row in r.json()],
                         "limit": _CC_MAX_CATALOGS})
    except Exception as e:
        return safe_error(e)

@app.get("/api/custom-catalog/<code>")
def cc_get(code):
    rl = check_rate_limit("cc_read", limit=60, window_s=60)
    if rl: return rl
    if not _cc_db_ready(): return _cc_unavailable()
    code = _cc_norm_code(code)
    if not code: return _cc_err("Format kode tidak valid (contoh: K7M2-Q9XA).", 400, "bad_code")
    viewer = None
    if request.headers.get("Authorization"):
        user, _err = _cc_auth()                 # optional: only used to recognise the owner
        viewer = user["id"] if user else None
    try:
        r = requests.get(_cc_url(), headers=_cc_headers(),
                         params={"code": f"eq.{code}", "select": "*", "limit": "1"}, timeout=10)
        if r.status_code != 200: raise RuntimeError(f"supabase get HTTP {r.status_code}: {r.text[:200]}")
        rows = r.json()
        # A private catalog looks exactly like a missing one to everyone but its owner.
        if not rows or (rows[0]["visibility"] != "public" and rows[0]["owner_id"] != viewer):
            return _cc_err(_CC_NOT_FOUND, 404, "not_found")
        return _cc_json(_cc_public(rows[0], viewer))
    except Exception as e:
        return safe_error(e)

@app.put("/api/custom-catalog/<code>")
def cc_update(code):
    rl = check_rate_limit("cc_write", limit=20, window_s=60)
    if rl: return rl
    if not _cc_db_ready(): return _cc_unavailable()
    code = _cc_norm_code(code)
    if not code: return _cc_err("Format kode tidak valid (contoh: K7M2-Q9XA).", 400, "bad_code")
    user, err = _cc_auth()
    if err: return err
    body = request.get_json(silent=True)
    if not isinstance(body, dict): return _cc_err("Body harus berupa JSON.", 400)
    patch = {}
    if "name" in body:
        name, e = _cc_clean_name(body["name"])
        if e: return _cc_err(e, 400)
        patch["name"] = name
    if "visibility" in body:
        if body["visibility"] not in ("public", "private"): return _cc_err("visibility harus public atau private.", 400)
        patch["visibility"] = body["visibility"]
    if "items" in body:
        items, e = _cc_clean_items(body["items"])
        if e: return _cc_err(e, 400)
        patch["items"] = items
    if not patch: return _cc_err("Tidak ada yang diubah.", 400)
    from datetime import datetime, timezone
    patch["updated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        # Filter on BOTH code and owner: someone else's catalog simply doesn't match.
        r = requests.patch(_cc_url(), headers=_cc_headers("return=representation"),
                           params={"code": f"eq.{code}", "owner_id": f"eq.{user['id']}"}, json=patch, timeout=10)
        if r.status_code != 200: raise RuntimeError(f"supabase update HTTP {r.status_code}: {r.text[:200]}")
        rows = r.json()
        if not rows: return _cc_err(_CC_NOT_FOUND, 404, "not_found")
        return _cc_json(_cc_public(rows[0], user["id"]))
    except Exception as e:
        return safe_error(e)

@app.delete("/api/custom-catalog/<code>")
def cc_delete(code):
    rl = check_rate_limit("cc_write", limit=20, window_s=60)
    if rl: return rl
    if not _cc_db_ready(): return _cc_unavailable()
    code = _cc_norm_code(code)
    if not code: return _cc_err("Format kode tidak valid (contoh: K7M2-Q9XA).", 400, "bad_code")
    user, err = _cc_auth()
    if err: return err
    try:
        r = requests.delete(_cc_url(), headers=_cc_headers("return=representation"),
                            params={"code": f"eq.{code}", "owner_id": f"eq.{user['id']}"}, timeout=10)
        if r.status_code not in (200, 204): raise RuntimeError(f"supabase delete HTTP {r.status_code}: {r.text[:200]}")
        if r.status_code == 200 and not r.json(): return _cc_err(_CC_NOT_FOUND, 404, "not_found")
        return _cc_json({"deleted": True, "code": code})
    except Exception as e:
        return safe_error(e)

def _repair_zip_signature(data: bytes) -> bytes:
    """
    Some upload/transfer paths (chat apps, some AV scanners, flaky device->PC
    transfers) have been observed to corrupt only the FIRST byte of an
    otherwise-intact ZIP file, turning the signature 50 4B 03 04 ("PK\\x03\\x04")
    into something like 60 4B 03 04. File size and every other byte stay
    correct in that case. If we see that exact pattern, patch byte 0 back to
    0x50 before handing the bytes to zipfile so users don't have to manually
    hex-edit their .prisma files.
    """
    if len(data) >= 4 and data[1:4] == b'\x4b\x03\x04' and data[0] != 0x50:
        return b'\x50' + data[1:]
    return data


@app.post("/api/prisma/parse")
def prisma_parse():
    import msgpack, zipfile as zf_module, io, base64

    if 'file' not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    upload = request.files['file']
    if not upload.filename.endswith('.prisma'):
        return jsonify({"error": "File must have .prisma extension"}), 400

    try:
        prisma_bytes = _repair_zip_signature(upload.read())
        prisma_buffer = io.BytesIO(prisma_bytes)

        meshes = []
        textures = {}

        with zf_module.ZipFile(prisma_buffer, 'r') as z:
            pobject_files = [n for n in z.namelist() if n.endswith('.pobject')]
            png_files = [n for n in z.namelist() if n.endswith('.png')]

            if not pobject_files:
                return jsonify({"error": "No mesh data (.pobject) found in .prisma file"}), 400

            for png_name in png_files:
                fname = os.path.basename(png_name)
                png_bytes = z.read(png_name)
                textures[fname] = base64.b64encode(png_bytes).decode('utf-8')

            for pobj_name in pobject_files:
                data = z.read(pobj_name)
                unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)
                unpacker.feed(data)
                objs = []
                try:
                    while True:
                        objs.append(unpacker.unpack())
                except msgpack.OutOfData:
                    pass

                geo_container = None
                for o in objs:
                    if isinstance(o, list) and len(o) == 1 and isinstance(o[0], list) and len(o[0]) == 11:
                        geo_container = o[0]
                        break
                if geo_container is None:
                    continue

                mesh_id = geo_container[0]
                positions = geo_container[8]
                normals = geo_container[3]
                uvs = geo_container[5]
                indices = geo_container[4]

                meshes.append({
                    "id": mesh_id,
                    "positions": positions,
                    "normals": normals,
                    "uvs": uvs,
                    "indices": indices
                })

        if not meshes:
            return jsonify({"error": "Could not extract any valid mesh geometry from this .prisma file"}), 400

        albedo_candidates = [f for f in textures if 'BaseColor' in f and 'baked' not in f and 'packed' not in f]
        albedo_tex = albedo_candidates[0] if albedo_candidates else (list(textures.keys())[0] if textures else None)
        normal_candidates = [f for f in textures if 'normal' in f.lower()]
        normal_tex = normal_candidates[0] if normal_candidates else None

        return jsonify({
            "meshes": meshes,
            "textures": textures,
            "albedoTexture": albedo_tex,
            "normalTexture": normal_tex
        })

    except zf_module.BadZipFile:
        return jsonify({"error": "Invalid .prisma file (not a valid archive)"}), 400
    except Exception as e:
        return jsonify({"error": f"Parsing failed: {str(e)}"}), 500


@app.post("/api/prisma/convert")
def prisma_convert():
    import msgpack, zipfile as zf_module, io

    if 'file' not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    upload = request.files['file']
    if not upload.filename.endswith('.prisma'):
        return jsonify({"error": "File must have .prisma extension"}), 400

    try:
        prisma_bytes = _repair_zip_signature(upload.read())
        prisma_buffer = io.BytesIO(prisma_bytes)

        obj_lines = ["# Converted from .prisma by 3DRBXMT"]
        mtl_lines = []
        vertex_offset = 0
        uv_offset = 0
        normal_offset = 0
        material_names = set()
        texture_data = {}

        base_name = upload.filename.rsplit('.', 1)[0]
        base_name = safe_filename(base_name)
        obj_lines.insert(1, f"mtllib {base_name}.mtl")
        obj_lines.append("")

        with zf_module.ZipFile(prisma_buffer, 'r') as z:
            pobject_files = [n for n in z.namelist() if n.endswith('.pobject')]
            png_files = [n for n in z.namelist() if n.endswith('.png')]

            if not pobject_files:
                return jsonify({"error": "No mesh data (.pobject) found in .prisma file"}), 400

            for png_name in png_files:
                fname = os.path.basename(png_name)
                texture_data[fname] = z.read(png_name)

            albedo_candidates = [f for f in texture_data if 'BaseColor' in f and 'baked' not in f and 'packed' not in f]
            albedo_tex = albedo_candidates[0] if albedo_candidates else (list(texture_data.keys())[0] if texture_data else None)
            normal_candidates = [f for f in texture_data if 'normal' in f.lower()]
            normal_tex = normal_candidates[0] if normal_candidates else None

            for pobj_name in pobject_files:
                data = z.read(pobj_name)
                unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)
                unpacker.feed(data)
                objs = []
                try:
                    while True:
                        objs.append(unpacker.unpack())
                except msgpack.OutOfData:
                    pass

                geo_container = None
                for o in objs:
                    if isinstance(o, list) and len(o) == 1 and isinstance(o[0], list) and len(o[0]) == 11:
                        geo_container = o[0]
                        break
                if geo_container is None:
                    continue

                mesh_id = geo_container[0]
                positions = geo_container[8]
                normals = geo_container[3]
                uvs = geo_container[5]
                indices = geo_container[4]

                mat_name = f"mat_{mesh_id[:8]}"
                material_names.add(mat_name)

                obj_lines.append(f"g mesh_{mesh_id[:8]}")
                obj_lines.append(f"o {mesh_id[:8]}")
                obj_lines.append(f"usemtl {mat_name}")

                for p in positions:
                    obj_lines.append(f"v {p[0]:.6f} {p[1]:.6f} {p[2]:.6f}")
                for uv in uvs:
                    obj_lines.append(f"vt {uv[0]:.6f} {uv[1]:.6f}")
                for n in normals:
                    obj_lines.append(f"vn {n[0]:.6f} {n[1]:.6f} {n[2]:.6f}")

                num_tris = len(indices) // 3
                for t in range(num_tris):
                    i0, i1, i2 = indices[t*3], indices[t*3+1], indices[t*3+2]
                    v0, v1, v2 = i0 + 1 + vertex_offset, i1 + 1 + vertex_offset, i2 + 1 + vertex_offset
                    vt0, vt1, vt2 = t*3 + 1 + uv_offset, t*3 + 2 + uv_offset, t*3 + 3 + uv_offset
                    vn0, vn1, vn2 = t*3 + 1 + normal_offset, t*3 + 2 + normal_offset, t*3 + 3 + normal_offset
                    obj_lines.append(f"f {v0}/{vt0}/{vn0} {v1}/{vt1}/{vn1} {v2}/{vt2}/{vn2}")

                vertex_offset += len(positions)
                uv_offset += len(uvs)
                normal_offset += len(normals)

            for mat_name in material_names:
                mtl_lines.append(f"newmtl {mat_name}")
                mtl_lines.append("Ka 1.000000 1.000000 1.000000")
                mtl_lines.append("Kd 1.000000 1.000000 1.000000")
                mtl_lines.append("Ks 0.000000 0.000000 0.000000")
                mtl_lines.append("d 1.0")
                mtl_lines.append("illum 2")
                if albedo_tex:
                    mtl_lines.append(f"map_Kd {albedo_tex}")
                if normal_tex:
                    mtl_lines.append(f"map_Bump {normal_tex}")
                mtl_lines.append("")

        if vertex_offset == 0:
            return jsonify({"error": "Could not extract any valid mesh geometry from this .prisma file"}), 400

        out_buffer = io.BytesIO()
        with zf_module.ZipFile(out_buffer, 'w', zf_module.ZIP_DEFLATED) as out_zip:
            out_zip.writestr(f"{base_name}.obj", '\n'.join(obj_lines))
            out_zip.writestr(f"{base_name}.mtl", '\n'.join(mtl_lines))
            for fname, fdata in texture_data.items():
                out_zip.writestr(fname, fdata)

        out_buffer.seek(0)
        return Response(
            out_buffer.read(),
            mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{base_name}_converted.zip")}
        )

    except zf_module.BadZipFile:
        return jsonify({"error": "Invalid .prisma file (not a valid archive)"}), 400
    except Exception as e:
        return jsonify({"error": f"Conversion failed: {str(e)}"}), 500


@app.get("/auth/status")
def auth_status():
    """Check apakah OAuth sudah dikonfigurasi."""
    return jsonify({
        "oauth_configured": bool(OAUTH_CLIENT_ID and OAUTH_CLIENT_SECRET),
        "client_id_set": bool(OAUTH_CLIENT_ID),
        "redirect_uri": OAUTH_REDIRECT_URI
    })




# ── EMOTE / ANIMATION → BVH EXPORT ──────────────────────────────────
# Reverse-engineered against a real UGC emote asset (see dev notes / chat log
# for the full byte-level derivation). Roblox's newer "CurveAnimation" format
# stores rotation/position as continuous per-axis FloatCurve instances rather
# than the older discrete Keyframe/Pose tree, so this is a separate pipeline
# from the classic ANIMATION_CLASSES/detect_animation_classes() rejection
# above — that logic is for *model* downloads correctly refusing to treat an
# animation-only file as a static mesh; this is for actually exporting the
# animation itself.
#
# VERIFIED end-to-end: BVH output from this pipeline was round-tripped
# through an independent BVH->GLTF conversion + Prisma3D import and produced
# the correct real Marketplace emote (right motion, right ~2.39s duration).
#
# STILL APPROXIMATE (flagged inline where used):
#   - Bone lengths: generic R15 stud proportions, not this avatar's real
#     bind pose (AnimationRigData's transform/preTransform/postTransform
#     blobs are custom-serialized and not yet decoded).
#   - Only handles CurveAnimation-format assets. Classic KeyframeSequence
#     animations (older uploads) are detected and rejected with a clear
#     "not yet supported" error rather than silently producing garbage.

_CURVEANIM_CLASSES = {"CurveAnimation", "EulerRotationCurve", "Vector3Curve", "FloatCurve", "MarkerCurve"}
_KEYFRAME_CLASSES = {"KeyframeSequence", "Keyframe", "Pose"}

_CURVE_TIME_SCALE = 1.0 / 10000.0  # best-guess fixed-point -> seconds (validated against real emote length)
_CURVE_FRAME_RATE = 30.0

_GENERIC_R15_OFFSETS = {
    "HumanoidRootPart": (0, 0, 0),
    "LowerTorso":    (0, 0, 0),
    "UpperTorso":    (0, 0.6, 0),
    "Head":          (0, 0.9, 0),
    "LeftUpperArm":  (0.6, 0.6, 0),
    "LeftLowerArm":  (0, -0.6, 0),
    "LeftHand":      (0, -0.6, 0),
    "RightUpperArm": (-0.6, 0.6, 0),
    "RightLowerArm": (0, -0.6, 0),
    "RightHand":     (0, -0.6, 0),
    "LeftUpperLeg":  (0.3, -0.5, 0),
    "LeftLowerLeg":  (0, -0.9, 0),
    "LeftFoot":      (0, -0.9, 0),
    "RightUpperLeg": (-0.3, -0.5, 0),
    "RightLowerLeg": (0, -0.9, 0),
    "RightFoot":     (0, -0.9, 0),
}


def _curveanim_zigzag_decode(u):
    return (u >> 1) ^ -(u & 1)


def _curveanim_read_referents(buf, count):
    """Referent decoder for the animation pipeline specifically. NOTE: this is
    deliberately NOT the same as the shared read_referent_array() above --
    cross-checked against this file's real PRNT hierarchy (INST referents vs
    PRNT child/parent referents must land in the same ID space, and only this
    zigzag+accumulate version does; read_referent_array's plain sign-extend
    produced systematically doubled/inconsistent IDs for this asset's referent
    range). This version is what was actually validated end-to-end (BVH output
    confirmed correct via external Blender/Prisma3D import matching the real
    Marketplace emote) -- left separate from read_referent_array rather than
    changing that shared function, since other existing features depend on it
    and weren't in scope to regression-test here."""
    raw = _read_interleaved_be_u32(buf, count)
    out, acc = [], 0
    for v in raw:
        acc = (acc + _curveanim_zigzag_decode(v)) & 0xFFFFFFFF
        out.append(acc if acc < 2**31 else acc - 2**32)
    return out


def _curveanim_parse_inst(chunks):
    """Same shape as parse_inst_chunks() but using _curveanim_read_referents()."""
    type_map = {}
    for name, body in chunks:
        if name != "INST":
            continue
        pos = 0
        type_id = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        nl = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        class_name = body[pos:pos+nl].decode("utf-8"); pos += nl
        is_service = body[pos]; pos += 1
        n = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        referents = _curveanim_read_referents(body[pos:pos+n*4], n) if n > 0 else []
        type_map[type_id] = {"class_name": class_name, "count": n, "referents": referents, "is_service": is_service}
    return type_map


def build_parent_map(chunks):
    """child_referent -> parent_referent, from the PRNT chunk, using the
    animation pipeline's own referent decoder (see _curveanim_read_referents)."""
    for name, body in chunks:
        if name != "PRNT":
            continue
        pos = 1
        pcount = struct.unpack("<I", body[pos:pos+4])[0]; pos += 4
        children = _curveanim_read_referents(body[pos:pos+pcount*4], pcount); pos += pcount*4
        parents = _curveanim_read_referents(body[pos:pos+pcount*4], pcount)
        return dict(zip(children, parents))
    return {}


def decode_float_curve_values(chunks, type_map):
    """Returns {referent: [(time_raw, value, tangentIn, tangentOut), ...]} for every
    FloatCurve instance's ValuesAndTimes property.

    Per-curve byte layout (VERIFIED against real data):
      [interpType:i32][keyframeCount:i32]
      keyframeCount x 14-byte records: [interpEnum:u16][value:f32][tangentIn:f32][tangentOut:f32]
      trailer: (keyframeCount+2) x i32: [const=1][keyframeCount][time_0]...[time_n-1]
    """
    fc_tid = next((tid for tid, info in type_map.items() if info["class_name"] == "FloatCurve"), None)
    if fc_tid is None:
        return {}
    fc_ids = type_map[fc_tid]["referents"]
    _, raw = find_prop_chunk(chunks, fc_tid, "ValuesAndTimes")
    if raw is None:
        return {}
    out = {}
    p = 0
    for fid in fc_ids:
        blen = struct.unpack_from("<i", raw, p)[0]; p += 4
        payload = raw[p:p+blen]; p += blen
        _interp, count = struct.unpack_from("<ii", payload, 0)
        records = payload[8:8+count*14]
        trailer = payload[8+count*14:]
        times = struct.unpack_from(f"<{count}i", trailer, 8) if count else ()
        keys = []
        for i in range(count):
            r = records[i*14:(i+1)*14]
            _enum = struct.unpack_from("<H", r, 0)[0]
            value, tin, tout = struct.unpack_from("<3f", r, 2)
            keys.append((times[i], value, tin, tout))
        out[fid] = keys
    return out


def _lerp_curve(keys, t):
    if not keys:
        return 0.0
    if t <= keys[0][0] * _CURVE_TIME_SCALE:
        return keys[0][1]
    if t >= keys[-1][0] * _CURVE_TIME_SCALE:
        return keys[-1][1]
    for i in range(len(keys) - 1):
        t0, v0 = keys[i][0] * _CURVE_TIME_SCALE, keys[i][1]
        t1, v1 = keys[i+1][0] * _CURVE_TIME_SCALE, keys[i+1][1]
        if t0 <= t <= t1:
            a = (t - t0) / (t1 - t0) if t1 > t0 else 0
            return v0 + (v1 - v0) * a
    return keys[-1][1]


def _extract_curve_rig(raw_bytes):
    """Shared first stage for both BVH and GLTF export: parse a CurveAnimation
    .rbxm and return the joint hierarchy + per-joint rotation/position curves.
    Raises RBXMParseError with a clear message if this isn't a CurveAnimation
    asset (e.g. it's the older KeyframeSequence format instead)."""
    chunks, _num_types, _num_instances = parse_chunks(raw_bytes)
    type_map = _curveanim_parse_inst(chunks)
    present = {info["class_name"] for info in type_map.values()}

    if "CurveAnimation" not in present:
        if present & _KEYFRAME_CLASSES:
            raise RBXMParseError(
                "Ini animasi format lama (KeyframeSequence), belum didukung — hanya CurveAnimation "
                "(format animasi baru Roblox) yang bisa diexport saat ini."
            )
        raise RBXMParseError("Bukan asset CurveAnimation yang valid.")

    parent_of = build_parent_map(chunks)

    def class_tid(name):
        return next((tid for tid, info in type_map.items() if info["class_name"] == name), None)

    def names_of(tid):
        if tid is None:
            return {}
        _, raw = find_prop_chunk(chunks, tid, "Name")
        if raw is None:
            return {}
        vals = decode_string_array(raw, type_map[tid]["count"])
        return dict(zip(type_map[tid]["referents"], vals))

    folder_tid = class_tid("Folder")
    fc_tid = class_tid("FloatCurve")

    folder_names = names_of(folder_tid)
    fc_names = names_of(fc_tid)
    fc_curves = decode_float_curve_values(chunks, type_map)

    children_of = {}
    for c, p in parent_of.items():
        children_of.setdefault(p, []).append(c)

    def class_of(ref):
        for tid, info in type_map.items():
            if ref in info["referents"]:
                return info["class_name"]
        return None

    joint_data = {}
    for fid, jname in folder_names.items():
        rot, pos = {}, {}
        for child in children_of.get(fid, []):
            ccls = class_of(child)
            if ccls == "EulerRotationCurve":
                for gc in children_of.get(child, []):
                    axis = fc_names.get(gc)
                    if axis in ("X", "Y", "Z"):
                        rot[axis] = fc_curves.get(gc, [])
            elif ccls == "Vector3Curve":
                for gc in children_of.get(child, []):
                    axis = fc_names.get(gc)
                    if axis in ("X", "Y", "Z"):
                        pos[axis] = fc_curves.get(gc, [])
        joint_data[jname] = {"rot": rot, "pos": pos, "folder_id": fid}

    if not joint_data:
        raise RBXMParseError("Tidak ada joint (Folder) yang ditemukan di CurveAnimation ini.")

    joint_parent = {}
    for jname, jd in joint_data.items():
        pid = parent_of.get(jd["folder_id"])
        joint_parent[jname] = folder_names.get(pid)  # None => root

    roots = [j for j, p in joint_parent.items() if p is None]
    if not roots:
        raise RBXMParseError("Tidak bisa menentukan root joint (hierarki rig rusak/tidak lengkap).")
    root_name = roots[0]

    def children_joints(jname):
        return [j for j, p in joint_parent.items() if p == jname]

    order = []
    def walk(j):
        order.append(j)
        for k in children_joints(j):
            walk(k)
    walk(root_name)

    all_times = set()
    for jd in joint_data.values():
        for curveset in (jd["rot"], jd["pos"]):
            for keys in curveset.values():
                for k in keys:
                    all_times.add(round(k[0] * _CURVE_TIME_SCALE, 6))
    if not all_times:
        all_times = {0.0}
    t_min, t_max = min(all_times), max(all_times)
    n_frames = max(2, int((t_max - t_min) * _CURVE_FRAME_RATE) + 1)
    frame_time = 1.0 / _CURVE_FRAME_RATE

    return {
        "joint_data": joint_data,
        "root_name": root_name,
        "order": order,
        "children_joints": children_joints,
        "t_min": t_min, "t_max": t_max,
        "n_frames": n_frames, "frame_time": frame_time,
    }


def curveanimation_to_bvh(raw_bytes):
    """Full pipeline: raw .rbxm bytes of a CurveAnimation asset -> BVH text."""
    import math

    rig = _extract_curve_rig(raw_bytes)
    joint_data, root_name, order = rig["joint_data"], rig["root_name"], rig["order"]
    children_joints = rig["children_joints"]
    t_min, n_frames, frame_time = rig["t_min"], rig["n_frames"], rig["frame_time"]

    lines = ["HIERARCHY"]

    def emit(jname, depth, is_root):
        indent = "  " * depth
        kw = "ROOT" if is_root else "JOINT"
        lines.append(f"{indent}{kw} {jname}")
        lines.append(f"{indent}{{")
        ox, oy, oz = _GENERIC_R15_OFFSETS.get(jname, (0, 0.5, 0))
        lines.append(f"{indent}  OFFSET {ox:.4f} {oy:.4f} {oz:.4f}")
        if is_root:
            lines.append(f"{indent}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
        else:
            lines.append(f"{indent}  CHANNELS 3 Zrotation Xrotation Yrotation")
        kids = children_joints(jname)
        if kids:
            for k in kids:
                emit(k, depth + 1, False)
        else:
            lines.append(f"{indent}  End Site")
            lines.append(f"{indent}  {{")
            lines.append(f"{indent}    OFFSET 0.0000 -0.3000 0.0000")
            lines.append(f"{indent}  }}")
        lines.append(f"{indent}}}")

    emit(root_name, 0, True)

    motion = ["MOTION", f"Frames: {n_frames}", f"Frame Time: {frame_time:.6f}"]
    for f in range(n_frames):
        t = t_min + f * frame_time
        row = []
        for jname in order:
            jd = joint_data[jname]
            if jname == root_name:
                px = _lerp_curve(jd["pos"].get("X", []), t)
                py = _lerp_curve(jd["pos"].get("Y", []), t)
                pz = _lerp_curve(jd["pos"].get("Z", []), t)
                row += [f"{px:.4f}", f"{py:.4f}", f"{pz:.4f}"]
            rz = math.degrees(_lerp_curve(jd["rot"].get("Z", []), t))
            rx = math.degrees(_lerp_curve(jd["rot"].get("X", []), t))
            ry = math.degrees(_lerp_curve(jd["rot"].get("Y", []), t))
            row += [f"{rz:.4f}", f"{rx:.4f}", f"{ry:.4f}"]
        motion.append(" ".join(row))

    return "\n".join(lines) + "\n" + "\n".join(motion) + "\n", {
        "joints": len(joint_data),
        "frames": n_frames,
        "duration_s": round(rig["t_max"] - t_min, 3),
    }


# ── quaternion helpers for GLTF export ──
# Composition order Z*X*Y verified against a real reference GLB (produced by
# assimp's standard BVH importer, converted from our own already-validated
# BVH output) to floating-point precision -- not a guess.
def _quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw*bx + ax*bw + ay*bz - az*by,
        aw*by - ax*bz + ay*bw + az*bx,
        aw*bz + ax*by - ay*bx + az*bw,
        aw*bw - ax*bx - ay*by - az*bz,
    )

def _quat_axis(deg, axis):
    import math
    r = math.radians(deg) / 2.0
    s, c = math.sin(r), math.cos(r)
    if axis == 'x': return (s, 0.0, 0.0, c)
    if axis == 'y': return (0.0, s, 0.0, c)
    return (0.0, 0.0, s, c)

def _euler_zxy_to_quat(z_deg, x_deg, y_deg):
    return _quat_mul(_quat_mul(_quat_axis(z_deg, 'z'), _quat_axis(x_deg, 'x')), _quat_axis(y_deg, 'y'))


def curveanimation_to_glb(raw_bytes):
    """Full pipeline: raw .rbxm bytes of a CurveAnimation asset -> a self-contained
    .glb (glTF 2.0 binary) with the node hierarchy + a real animation clip
    (quaternion rotation channels, translation on the root). No mesh/skin --
    animation-only, meant to be applied to an already-rigged avatar, same as
    the BVH export. Rotation math verified against a real assimp-generated
    reference (see _euler_zxy_to_quat)."""
    import math

    rig = _extract_curve_rig(raw_bytes)
    joint_data, root_name, order = rig["joint_data"], rig["root_name"], rig["order"]
    t_min, n_frames, frame_time = rig["t_min"], rig["n_frames"], rig["frame_time"]

    node_index = {name: i for i, name in enumerate(order)}
    nodes = []
    rest_global_pos = {}  # joint name -> (x,y,z) rest-pose position in model space
    for jname in order:
        ox, oy, oz = _GENERIC_R15_OFFSETS.get(jname, (0, 0.5, 0))
        node = {
            "name": jname,
            "translation": [ox, oy, oz],
            "rotation": [0.0, 0.0, 0.0, 1.0],
        }
        kids = [node_index[k] for k in rig["children_joints"](jname)]
        if kids:
            node["children"] = kids
        nodes.append(node)
        # rest pose here is a pure translation chain (identity rest rotations),
        # so global position is just the cumulative sum of parent offsets
        parent_names = [p for p in order if jname in rig["children_joints"](p)]
        px, py, pz = rest_global_pos.get(parent_names[0], (0, 0, 0)) if parent_names else (0, 0, 0)
        rest_global_pos[jname] = (px + ox, py + oy, pz + oz)

    times = [round(t_min + f * frame_time - t_min, 6) for f in range(n_frames)]  # relative to t_min, starts at 0

    buffer_blob = bytearray()
    accessors = []
    buffer_views = []

    def push_accessor(values, comp_type, acc_type, count):
        """values: flat list of floats. Appends to the shared binary blob,
        4-byte aligned (required by GLTF spec), and returns the accessor index."""
        while len(buffer_blob) % 4 != 0:
            buffer_blob.append(0)
        byte_offset = len(buffer_blob)
        packed = struct.pack(f"<{len(values)}f", *values)
        buffer_blob.extend(packed)
        bv_index = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": byte_offset, "byteLength": len(packed)})
        acc = {"bufferView": bv_index, "componentType": comp_type, "count": count, "type": acc_type}
        if acc_type == "SCALAR":
            acc["min"] = [min(values)]; acc["max"] = [max(values)]
        accessors.append(acc)
        return len(accessors) - 1

    def push_accessor_ints(values, comp_type, struct_char, acc_type, count, unsigned=True):
        """Like push_accessor but for integer data (indices, JOINTS_0)."""
        while len(buffer_blob) % 4 != 0:
            buffer_blob.append(0)
        byte_offset = len(buffer_blob)
        packed = struct.pack(f"<{len(values)}{struct_char}", *values)
        buffer_blob.extend(packed)
        bv_index = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": byte_offset, "byteLength": len(packed)})
        acc = {"bufferView": bv_index, "componentType": comp_type, "count": count, "type": acc_type}
        if acc_type == "SCALAR":
            acc["min"] = [min(values)]; acc["max"] = [max(values)]
        accessors.append(acc)
        return len(accessors) - 1

    FLOAT = 5126
    time_acc = push_accessor(times, FLOAT, "SCALAR", n_frames)

    channels, samplers = [], []

    def add_channel(node_idx, path, values_flat, n_components, acc_type):
        out_acc = push_accessor(values_flat, FLOAT, acc_type, n_frames)
        samplers.append({"input": time_acc, "interpolation": "LINEAR", "output": out_acc})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": node_idx, "path": path}})

    for jname in order:
        jd = joint_data[jname]
        node_idx = node_index[jname]

        rot_flat = []
        for f in range(n_frames):
            t = t_min + f * frame_time
            rz = math.degrees(_lerp_curve(jd["rot"].get("Z", []), t))
            rx = math.degrees(_lerp_curve(jd["rot"].get("X", []), t))
            ry = math.degrees(_lerp_curve(jd["rot"].get("Y", []), t))
            qx, qy, qz, qw = _euler_zxy_to_quat(rz, rx, ry)
            rot_flat += [qx, qy, qz, qw]
        add_channel(node_idx, "rotation", rot_flat, 4, "VEC4")

        if jname == root_name:
            pos_flat = []
            for f in range(n_frames):
                t = t_min + f * frame_time
                px = _lerp_curve(jd["pos"].get("X", []), t)
                py = _lerp_curve(jd["pos"].get("Y", []), t)
                pz = _lerp_curve(jd["pos"].get("Z", []), t)
                pos_flat += [px, py, pz]
            add_channel(node_idx, "translation", pos_flat, 3, "VEC3")

    # Skins block. inverseBindMatrices now use the REAL rest-pose global joint
    # positions (computed above from the offset chain, valid since rest
    # rotations are identity -- this is correct, not a placeholder, for the
    # translation part; true bone-length accuracy still depends on
    # AnimationRigData's undecoded transform blobs, see module docstring).
    def _translate_mat4(x, y, z):
        return [1,0,0,0, 0,1,0,0, 0,0,1,0, x,y,z,1]

    ibm_flat = []
    for jname in order:
        gx, gy, gz = rest_global_pos[jname]
        ibm_flat += _translate_mat4(-gx, -gy, -gz)
    ibm_acc = push_accessor(ibm_flat, FLOAT, "MAT4", len(order))
    skins = [{
        "name": "skeleton",
        "joints": [node_index[j] for j in order],
        "skeleton": node_index[root_name],
        "inverseBindMatrices": ibm_acc,
    }]

    # Visible mesh: a small cube at each joint's rest-pose position, 100%
    # skinned to that joint, so the skeleton is actually visible and animates
    # -- a skins block alone renders nothing in most viewers (Blender
    # synthesizes a visual armature from it, but that's Blender-specific, not
    # part of the glTF spec; Prisma3D and most other viewers need real
    # geometry to draw). Cosmetic only, purely to visualize the bones.
    HALF = 0.08
    CUBE_OFFSETS = [(-HALF,-HALF,-HALF),(HALF,-HALF,-HALF),(HALF,HALF,-HALF),(-HALF,HALF,-HALF),
                    (-HALF,-HALF,HALF),(HALF,-HALF,HALF),(HALF,HALF,HALF),(-HALF,HALF,HALF)]
    CUBE_TRIS = [0,1,2, 0,2,3, 4,6,5, 4,7,6, 0,4,5, 0,5,1,
                 1,5,6, 1,6,2, 2,6,7, 2,7,3, 3,7,4, 3,4,0]
    UNSIGNED_SHORT = 5123
    primitives = []
    for jidx, jname in enumerate(order):
        gx, gy, gz = rest_global_pos[jname]
        positions = []
        for dx, dy, dz in CUBE_OFFSETS:
            positions += [gx + dx, gy + dy, gz + dz]
        pos_acc = push_accessor(positions, FLOAT, "VEC3", 8)
        # every vertex of this cube is 100% weighted to joint jidx
        joints_flat = [jidx, 0, 0, 0] * 8
        joints_acc = push_accessor_ints(joints_flat, UNSIGNED_SHORT, "H", "VEC4", 8)
        weights_flat = [1.0, 0.0, 0.0, 0.0] * 8
        weights_acc = push_accessor(weights_flat, FLOAT, "VEC4", 8)
        idx_acc = push_accessor_ints(CUBE_TRIS, UNSIGNED_SHORT, "H", "SCALAR", len(CUBE_TRIS))
        primitives.append({
            "attributes": {"POSITION": pos_acc, "JOINTS_0": joints_acc, "WEIGHTS_0": weights_acc},
            "indices": idx_acc,
            "material": 0,
        })

    meshes = [{"name": "bone_markers", "primitives": primitives}]
    materials = [{"name": "bone", "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.6, 0.1, 1.0]}}]

    # skinned-mesh node: separate from the joint hierarchy, references the
    # skeleton root via "skeleton" and gets deformed by the skin's joints
    mesh_node_index = len(nodes)
    nodes.append({"name": "bone_markers", "mesh": 0, "skin": 0})

    gltf_json = {
        "asset": {"version": "2.0", "generator": "3DRBXMT CurveAnimation exporter"},
        "scene": 0,
        "scenes": [{"nodes": [node_index[root_name], mesh_node_index]}],
        "nodes": nodes,
        "skins": skins,
        "meshes": meshes,
        "materials": materials,
        "animations": [{"name": "Motion", "channels": channels, "samplers": samplers}],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(buffer_blob)}],
    }

    json_bytes = json.dumps(gltf_json, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "  # GLTF spec: JSON chunk padded with spaces
    bin_bytes = bytes(buffer_blob)
    while len(bin_bytes) % 4 != 0:
        bin_bytes += b"\x00"  # BIN chunk padded with zero bytes

    total_len = 12 + (8 + len(json_bytes)) + (8 + len(bin_bytes))
    glb = bytearray()
    glb += struct.pack("<4sII", b"glTF", 2, total_len)
    glb += struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
    glb += struct.pack("<I4s", len(bin_bytes), b"BIN\x00") + bin_bytes

    return bytes(glb), {
        "joints": len(joint_data),
        "frames": n_frames,
        "duration_s": round(rig["t_max"] - t_min, 3),
    }


@app.get("/api/animation/info")
def animation_info():
    """Resolve an Animation catalog/asset ID -> metadata, without downloading the
    full BVH yet. Two-hop fetch: the given ID is usually a thin Animation stub
    whose real content lives at a second AnimationId it points to."""
    aid = request.args.get("asset_id", "")
    if not aid:
        return jsonify({"error": "asset_id required"}), 400
    rl = check_rate_limit("item", limit=20, window_s=60)
    if rl: return rl
    try:
        s = get_scraper()
        stub = fetch_asset_raw_bytes(aid, s)
        chunks, _, _ = parse_chunks(stub)
        type_map = _curveanim_parse_inst(chunks)
        anim_tid = next((tid for tid, info in type_map.items() if info["class_name"] == "Animation"), None)
        if anim_tid is None:
            return jsonify({"error": "Asset ini bukan Animation stub."}), 400
        _, raw = find_prop_chunk(chunks, anim_tid, "AnimationId")
        if raw is None:
            return jsonify({"error": "AnimationId tidak ditemukan di stub ini."}), 400
        real_ref = decode_string_array(raw, 1)[0]
        real_id = re.search(r"\d+", real_ref)
        if not real_id:
            return jsonify({"error": f"AnimationId tidak valid: {real_ref}"}), 400
        real_id = real_id.group(0)

        real_bytes = fetch_asset_raw_bytes(real_id, s)
        real_chunks, _, _ = parse_chunks(real_bytes)
        real_type_map = _curveanim_parse_inst(real_chunks)
        present = {info["class_name"] for info in real_type_map.values()}

        if "CurveAnimation" in present:
            fmt = "curve"
            joint_count = sum(info["count"] for info in real_type_map.values() if info["class_name"] == "Folder")
        elif present & _KEYFRAME_CLASSES:
            fmt = "keyframe"
            joint_count = None
        else:
            fmt = "unknown"
            joint_count = None

        return jsonify({
            "stub_asset_id": aid,
            "real_asset_id": real_id,
            "format": fmt,
            "bvh_supported": fmt == "curve",
            "joint_count": joint_count,
        })
    except RBXMParseError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return safe_error(e)


def _resolve_and_convert_animation(aid, fmt, s):
    """Shared core of /api/animation/download-full and /api/animation/download-bundle:
    resolve a raw asset ID (which may be a thin Animation stub pointing at the real
    CurveAnimation/KeyframeSequence via AnimationId, or may already BE the real asset)
    down to real animation bytes, then convert to BVH text or a GLB binary.
    Raises (RBXMParseError / requests errors / etc.) on failure -- callers decide how
    to report it: a single 4xx for one asset, or a per-component entry in a bundle zip."""
    stub = fetch_asset_raw_bytes(aid, s)
    chunks, _, _ = parse_chunks(stub)
    type_map = _curveanim_parse_inst(chunks)
    anim_tid = next((tid for tid, info in type_map.items() if info["class_name"] == "Animation"), None)

    # Some asset IDs already point directly at the real CurveAnimation/KeyframeSequence
    # asset rather than a thin Animation stub -- only follow AnimationId if this
    # actually IS a stub.
    if anim_tid is not None:
        _, raw = find_prop_chunk(chunks, anim_tid, "AnimationId")
        if raw is None:
            raise RBXMParseError("AnimationId tidak ditemukan di stub ini.")
        real_ref = decode_string_array(raw, 1)[0]
        real_id_match = re.search(r"\d+", real_ref)
        if not real_id_match:
            raise RBXMParseError(f"AnimationId tidak valid: {real_ref}")
        real_id = real_id_match.group(0)
        real_bytes = fetch_asset_raw_bytes(real_id, s)
    else:
        real_id = aid
        real_bytes = stub

    safe_name = safe_filename(f"emote_{real_id}")
    if fmt == "gltf":
        glb_bytes, meta = curveanimation_to_glb(real_bytes)
        return safe_name, glb_bytes, "model/gltf-binary", "glb", meta
    else:
        bvh_text, meta = curveanimation_to_bvh(real_bytes)
        return safe_name, bvh_text.encode("utf-8"), "text/plain", "bvh", meta


@app.get("/api/animation/download-full")
def animation_download_full():
    aid = request.args.get("asset_id", "")
    fmt = request.args.get("format", "bvh").lower()  # "bvh" atau "gltf"
    if not aid:
        return jsonify({"error": "asset_id required"}), 400
    if fmt not in ("bvh", "gltf"):
        return jsonify({"error": "format harus 'bvh' atau 'gltf'"}), 400
    rl = check_rate_limit("item", limit=15, window_s=60)
    if rl: return rl
    try:
        s = get_scraper()
        safe_name, content, mimetype, ext, meta = _resolve_and_convert_animation(aid, fmt, s)
        return Response(
            content,
            mimetype=mimetype,
            headers={
                "Content-Disposition": content_disposition(f"{safe_name}.{ext}"),
                "X-Animation-Joints": str(meta["joints"]),
                "X-Animation-Frames": str(meta["frames"]),
                "X-Animation-Duration": str(meta["duration_s"]),
            },
        )
    except RBXMParseError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return safe_error(e)


@app.get("/api/animation/download-bundle")
def animation_download_bundle():
    """True Animation Bundle (bundleType AvatarAnimations -- e.g. an emote pack with
    several moves inside, as opposed to a single standalone Emote/Animation catalog
    asset) -> one ZIP with every component's BVH/GLB. Components are converted
    concurrently and per-component failures don't abort the whole request, the same
    error-tolerant pattern item_v2()'s Bundle fallback already uses for meshes
    (README.txt inside the ZIP lists which components succeeded/failed)."""
    bid = request.args.get("bundle_id", "")
    fmt = request.args.get("format", "bvh").lower()
    if not bid:
        return jsonify({"error": "bundle_id required"}), 400
    if fmt not in ("bvh", "gltf"):
        return jsonify({"error": "format harus 'bvh' atau 'gltf'"}), 400
    rl = check_rate_limit("item", limit=15, window_s=60)
    if rl: return rl
    try:
        bundle_id = int(bid)
    except ValueError:
        return jsonify({"error": "bundle_id harus berupa angka"}), 400
    try:
        s = get_scraper()
        bundle = _resolve_bundle(bundle_id, s)
        if not bundle:
            return jsonify({"error": f"Bundle {bid} tidak ditemukan."}), 404
        if not bundle.get("isAnimationBundle"):
            return jsonify({"error": f"'{bundle['name']}' bukan Animation Bundle."}), 400
        if not bundle["asset_ids"]:
            return jsonify({"error": f"Bundle '{bundle['name']}' tidak punya komponen animasi."}), 502

        results = []  # (safe_name_or_label, ok, content_bytes_or_err_str, ext)
        with ThreadPoolExecutor(max_workers=min(BATCH_WORKERS, len(bundle["asset_ids"]))) as ex:
            futs = {ex.submit(_resolve_and_convert_animation, cid, fmt, s): cid for cid in bundle["asset_ids"]}
            for fut in as_completed(futs):
                cid = futs[fut]
                try:
                    safe_name, content, _mimetype, ext, _meta = fut.result()
                    results.append((safe_name, True, content, ext))
                except Exception as ce:
                    results.append((f"asset_{cid}", False, str(ce), None))

        if not any(r[1] for r in results):
            return jsonify({"error": f"Semua komponen animasi bundle '{bundle['name']}' gagal dikonversi."}), 502

        readme = (
            f"Bundle : {bundle['name']}\n"
            f"Format : {fmt.upper()}\n\n"
            "Komponen:\n" + "\n".join(
                f"- {n}: {'OK' if ok else 'GAGAL - ' + str(c)}" for n, ok, c, _ in results
            ) + "\n"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, ok, content, ext in results:
                if ok:
                    zf.writestr(f"{name}.{ext}", content)
            zf.writestr("README.txt", readme)
        buf.seek(0)
        safe_bundle_name = safe_filename(bundle["name"])
        resp = Response(buf.read(), mimetype="application/zip",
            headers={"Content-Disposition": content_disposition(f"{safe_bundle_name}_{fmt}.zip")})
        if any(not r[1] for r in results):   # partial bundle: keep it out of edge/CDN caches
            resp.headers["Cache-Control"] = "no-store"
        return resp
    except RBXMParseError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return safe_error(e)


if __name__ == "__main__":
    port=int(os.getenv("PORT",8000))
    print(f"Server jalan di http://0.0.0.0:{port}")
    app.run(host="0.0.0.0",port=port,debug=False)
