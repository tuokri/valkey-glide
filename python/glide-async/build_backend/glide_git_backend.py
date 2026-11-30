# Copyright Valkey GLIDE Project Contributors - SPDX Identifier: Apache-2.0
"""PEP 517 backend that makes glide-async installable straight from Git.

Upstream builds the async wheel through ``python/dev.py``, which vendors the
``glide_shared`` package (protobuf modules, the ``_fast_response`` extension
and the ``glide_ffi`` native library) into ``python/glide_shared`` before
calling maturin. This backend performs those steps and then delegates to
maturin, so
``pip install "valkey-glide @ git+...#subdirectory=python/glide-async"``
produces a working wheel.

Environment variables:
    GLIDE_BUILD_PROFILE: "release" (default) or "debug" for the vendored
        native libraries. Use ``MATURIN_PEP517_ARGS="--profile dev"`` to build
        the glide-async extension itself in debug mode as well.
"""

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import maturin

ASYNC_DIR = Path(__file__).resolve().parent.parent
PYTHON_DIR = ASYNC_DIR.parent
GLIDE_ROOT = PYTHON_DIR.parent
SHARED_SRC_DIR = PYTHON_DIR / "glide-shared"
SHARED_PKG_SRC = SHARED_SRC_DIR / "glide_shared"
VENDORED_SHARED = ASYNC_DIR / "python" / "glide_shared"
FFI_DIR = GLIDE_ROOT / "ffi"
PROTO_SRC = GLIDE_ROOT / "glide-core" / "src" / "protobuf"

FFI_LIB_NAMES = {
    "Linux": "libglide_ffi.so",
    "Darwin": "libglide_ffi.dylib",
    "Windows": "glide_ffi.dll",
}


def _release() -> bool:
    return os.environ.get("GLIDE_BUILD_PROFILE", "release").lower() != "debug"


def _run(cmd, cwd: Path) -> None:
    cmd = [str(c) for c in cmd]
    print(f"[glide-git-backend] {' '.join(cmd)} (cwd={cwd})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def _generate_protobuf(dest: Path) -> None:
    protos = sorted(PROTO_SRC.glob("*.proto"))
    _run(
        [
            sys.executable,
            "-m",
            "grpc_tools.protoc",
            f"-Iprotobuf={PROTO_SRC}",
            f"--python_out={dest}",
            f"--pyi_out={dest}",
            *protos,
        ],
        cwd=GLIDE_ROOT,
    )


def _build_fast_response(dest: Path) -> None:
    with tempfile.TemporaryDirectory() as out:
        cmd = [
            sys.executable,
            "-m",
            "maturin",
            "build",
            "--locked",
            "--interpreter",
            sys.executable,
            "--out",
            out,
        ]
        if _release():
            cmd.append("--release")
        _run(cmd, cwd=SHARED_SRC_DIR)
        wheels = list(Path(out).glob("*.whl"))
        if len(wheels) != 1:
            raise RuntimeError(f"expected one glide-shared wheel, got {wheels}")
        with zipfile.ZipFile(wheels[0]) as whl:
            for name in whl.namelist():
                if name.startswith("glide_shared/_fast_response"):
                    (dest / Path(name).name).write_bytes(whl.read(name))
                    return
    raise RuntimeError("glide-shared wheel did not contain _fast_response")


def _build_ffi(dest: Path) -> None:
    lib_name = FFI_LIB_NAMES.get(platform.system())
    if lib_name is None:
        raise RuntimeError(f"unsupported platform: {platform.system()}")
    target_dir = Path(os.environ["CARGO_TARGET_DIR"])
    cmd = [
        "cargo",
        "rustc",
        "--lib",
        "--crate-type",
        "cdylib",
        "--locked",
        "--target-dir",
        target_dir,
    ]
    if _release():
        cmd.append("--release")
    _run(cmd, cwd=FFI_DIR)
    profile = "release" if _release() else "debug"
    shutil.copy2(target_dir / profile / lib_name, dest / lib_name)


def _vendor_glide_shared() -> None:
    # Share one target dir between the three Rust builds to save disk and time.
    os.environ.setdefault("CARGO_TARGET_DIR", str(GLIDE_ROOT / "target"))
    if VENDORED_SHARED.exists():
        shutil.rmtree(VENDORED_SHARED)
    shutil.copytree(SHARED_PKG_SRC, VENDORED_SHARED)
    _generate_protobuf(VENDORED_SHARED)
    _build_fast_response(VENDORED_SHARED)
    _build_ffi(VENDORED_SHARED)


get_requires_for_build_wheel = maturin.get_requires_for_build_wheel
prepare_metadata_for_build_wheel = maturin.prepare_metadata_for_build_wheel
get_requires_for_build_sdist = maturin.get_requires_for_build_sdist
build_sdist = maturin.build_sdist


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    _vendor_glide_shared()
    return maturin.build_wheel(wheel_directory, config_settings, metadata_directory)


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    _vendor_glide_shared()
    return maturin.build_editable(wheel_directory, config_settings, metadata_directory)
