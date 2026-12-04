from __future__ import annotations

import os
import stat

import pytest

from tests.conftest import build_minimal_apk, build_minimal_pe
from xenarch.analysis.apk import analyze_apk
from xenarch.analysis.classify import classify
from xenarch.analysis.pe import analyze_pe
from xenarch.analysis.pipeline import PipelineError, ProjectService


def test_classify_by_content_not_extension(tmp_path):
    pe = build_minimal_pe(tmp_path / "looks_like.txt")
    c = classify(pe)
    assert c["type"] == "pe" and c["format"] == "PE32+" and c["arch"] == "x64" and not c["dll"]
    dll = build_minimal_pe(tmp_path / "x.bin", dll=True, dotnet=True)
    c2 = classify(dll)
    assert c2["dll"] and c2["dotnet"]
    apk = build_minimal_apk(tmp_path / "a.zip")
    assert classify(apk)["type"] == "apk"
    (tmp_path / "u.exe").write_bytes(b"hello world")
    assert classify(tmp_path / "u.exe")["type"] == "unknown"


def test_pe_analysis(tmp_path):
    r = analyze_pe(build_minimal_pe(tmp_path / "t.exe"))
    o = r["observed"]
    assert o["sections"][0]["name"] == ".text"
    assert o["aslr"] and o["dep_nx"]
    assert o["authenticode_present"] is False
    assert r["not_examined"]


def test_apk_analysis(tmp_path):
    r = analyze_apk(build_minimal_apk(tmp_path / "t.apk"))
    o = r["observed"]
    assert list(o["dex_files"]) == ["classes.dex"]
    assert o["native_libs"] == {"arm64-v8a": ["libdemo.so"]}
    assert r["not_examined"]


async def test_pipeline_requires_authorization(db, tmp_path):
    svc = ProjectService(db, tmp_path / "projects")
    with pytest.raises(PipelineError):
        await svc.create("x", "windows", authorized=False)


async def test_pipeline_import_readonly_original(db, tmp_path):
    svc = ProjectService(db, tmp_path / "projects")
    p = await svc.create("demo", "windows", authorized=True)
    src = build_minimal_pe(tmp_path / "sample.exe")
    r = await svc.import_file(p["id"], src, "../../evil name.exe")
    assert r["classification"]["type"] == "pe"
    stored = list((tmp_path / "projects" / p["id"] / "original").iterdir())
    assert len(stored) == 1 and ".." not in stored[0].name
    assert not (os.stat(stored[0]).st_mode & stat.S_IWRITE)
    a = await svc.artifact(r["id"])
    assert "stored_path" not in a and a["analysis"]["sha256"] == r["sha256"]
    os.chmod(stored[0], stat.S_IWRITE)  # allow tmp cleanup on Windows
