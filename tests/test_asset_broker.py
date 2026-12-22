"""Regression tests for Huforree Studio Vault Auto-Indexer, Inbox Zip Unpack & Semantic Search."""
from __future__ import annotations

import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from core.asset_broker import (
    INBOX_FOLDER,
    export_android_mipmaps,
    scan_and_index_vault,
    search_vault,
)


def _write_minimal_rgba_png(path: Path, width: int, height: int) -> None:
    """Create a valid RGBA PNG using only Python stdlib (no Pillow required)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Row 0 has a transparent pixel (alpha=0), rest opaque green
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0
        for x in range(width):
            alpha = 0 if (x == 0 and y == 0) else 255
            raw.extend((34, 197, 94, alpha))

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")
    path.write_bytes(png)


def test_vault_inbox_zip_auto_unpack_and_semantic_search(tmp_path: Path):
    vault = tmp_path / "studio_vault"
    inbox = vault / INBOX_FOLDER
    inbox.mkdir(parents=True, exist_ok=True)

    # Create a mock purchased Unity UI zip dropped straight into 00_INBOX_THA_VAO_DAY/
    tmp_btn = tmp_path / "BTN_Green_Play_3D.png"
    _write_minimal_rgba_png(tmp_btn, 16, 8)

    zpath = inbox / "UnityCasualUI.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.write(tmp_btn, arcname="Buttons/BTN_Green_Play_3D.png")

    sfx_file = vault / "audio/sfx/sfx_jump_boing.ogg"
    sfx_file.parent.mkdir(parents=True, exist_ok=True)
    sfx_file.write_bytes(b"OggS-fake-sfx")

    catalog = scan_and_index_vault(vault, unpack_zips=True)
    assert "UnityCasualUI.zip" in catalog["unpacked_zips"]
    assert catalog["total_assets"] == 2
    assert catalog["counts_by_kind"]["ui_button"] == 1
    assert catalog["counts_by_kind"]["sfx"] == 1
    assert (vault / "catalog.json").is_file()

    # Semantic search: "button green play" finds the unpacked Unity button
    res_btn = search_vault(query="button green play", kind="ui_button", vault_dir=vault)
    assert len(res_btn["results"]) == 1
    assert res_btn["results"][0]["name"] == "BTN_Green_Play_3D.png"

    # Synonym search: "hop" matches "jump" SFX
    res_sfx = search_vault(query="hop", kind="sfx", vault_dir=vault)
    assert len(res_sfx["results"]) == 1
    assert res_sfx["results"][0]["name"] == "sfx_jump_boing.ogg"


def test_export_android_mipmaps_generates_all_5_densities(tmp_path: Path):
    pytest.importorskip("PIL")
    src = tmp_path / "master_icon.png"
    _write_minimal_rgba_png(src, 32, 32)
    res_dir = tmp_path / "android/res"
    written = export_android_mipmaps(src, res_dir)
    assert len(written) == 5
    for p in written:
        assert Path(p).is_file()
