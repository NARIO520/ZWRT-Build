#!/usr/bin/env python3
"""合并各机型的原始 APK feed 目录，按 feed 分目录签名 packages.adb，生成 Pages 站点源目录。

输入：deploy-pages 下载的 ZWRT-PKGS-* artifact，每个内含 pkg-bundle.tar，结构为
  bin/packages/aarch64_cortex-a53/<feed>/*.apk   （用户态 feed）
  bin/targets/zte/zx279133/packages/*.apk        （kmod 等 target 包）
  public-key.pem / tools/apk / tools/lib / meta.env

输出：<site>/packages/aarch64_cortex-a53/<feed>/ 与 <site>/targets/zte/zx279133/packages/，
      每个目录内 .apk + 重新签名生成的 packages.adb；同时输出 public-key.pem 与 merge-report.json。
合并策略：不同机型产出的同名同版本包内容一致则去重；若内容不同（如各机型专属 base-files），
以 --canonical 指定机型（默认 star_sg350h）为准，其余差异记录在 merge-report.json 并告警。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

EXIT_NO_BUNDLES = 3


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def device_from_artifact_dir(name: str) -> str:
    # ZWRT-PKGS-<device>-<run_number>
    m = re.match(r"^ZWRT-PKGS-(.+)-[0-9]+$", name)
    return m.group(1) if m else name


def extract_bundle(tar_path: Path, dest: Path) -> None:
    with tarfile.open(tar_path, "r:*") as tf:
        for member in tf.getmembers():
            # 防御路径穿越
            target = (dest / member.name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise RuntimeError(f"unsafe path in {tar_path}: {member.name}")
        tf.extractall(dest)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundles", required=True, help="directory containing */pkg-bundle.tar")
    ap.add_argument("--site", required=True)
    ap.add_argument("--arch", default="aarch64_cortex-a53")
    ap.add_argument("--target", default="zte/zx279133")
    ap.add_argument("--canonical", default="star_sg350h")
    ap.add_argument("--meta-out", default="", help="write KEY=VALUE lines (for $GITHUB_OUTPUT)")
    args = ap.parse_args()

    bundles_dir = Path(args.bundles)
    site = Path(args.site)
    tar_paths = sorted(bundles_dir.glob("*/pkg-bundle.tar"))
    if not tar_paths:
        print(f"[WARN] no pkg-bundle.tar found under {bundles_dir}", file=sys.stderr)
        return EXIT_NO_BUNDLES

    if site.exists():
        shutil.rmtree(site)
    site.mkdir(parents=True)

    tmp = Path(tempfile.mkdtemp(prefix="apk-merge-"))
    roots: list[tuple[str, Path]] = []
    for tp in tar_paths:
        dest = tmp / device_from_artifact_dir(tp.parent.name)
        dest.mkdir(parents=True, exist_ok=True)
        extract_bundle(tp, dest)
        meta = parse_env_file(dest / "meta.env")
        device = meta.get("DEVICE") or device_from_artifact_dir(tp.parent.name)
        roots.append((device, dest))

    # 优先处理 canonical 机型，确保其专属包（如 base-files）成为合并结果
    roots.sort(key=lambda item: (0 if item[0] == args.canonical else 1, item[0]))
    device_order = [d for d, _ in roots]
    print(f"[i] 合并 {len(roots)} 个机型软件包：{', '.join(device_order)}（优先机型 {args.canonical}）")

    copied = 0
    deduped = 0
    conflicts: list[dict[str, str]] = []
    hashes: dict[str, str] = {}
    kept_by: dict[str, str] = {}

    def copy_apk(src: Path, dest_dir: Path, device: str) -> None:
        nonlocal copied, deduped
        rel = f"{dest_dir.relative_to(site)}/{src.name}"
        dest = dest_dir / src.name
        if not dest.exists():
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            hashes[rel] = sha256_file(dest)
            kept_by[rel] = device
            copied += 1
            return
        h = sha256_file(src)
        if hashes.get(rel) == h:
            deduped += 1
            return
        conflicts.append(
            {
                "path": rel,
                "kept_from": kept_by.get(rel, ""),
                "ignored_from": device,
                "kept_sha256": hashes.get(rel, ""),
                "ignored_sha256": h,
            }
        )

    for device, root in roots:
        arch_root = root / "bin" / "packages" / args.arch
        if arch_root.is_dir():
            for feed_dir in sorted(p for p in arch_root.iterdir() if p.is_dir()):
                dest_dir = site / "packages" / args.arch / feed_dir.name
                for apk in sorted(feed_dir.glob("*.apk")):
                    copy_apk(apk, dest_dir, device)
        target_root = root / "bin" / "targets" / args.target / "packages"
        if target_root.is_dir():
            dest_dir = site / "targets" / args.target / "packages"
            for apk in sorted(target_root.glob("*.apk")):
                copy_apk(apk, dest_dir, device)

    if copied == 0:
        print("[WARN] 合并后没有任何 .apk 文件", file=sys.stderr)
        return EXIT_NO_BUNDLES

    # 公钥：所有机型一致（固定 Secret 派生）
    pub = None
    for _, root in roots:
        if (root / "public-key.pem").is_file():
            pub = root / "public-key.pem"
            break
    if pub is None:
        print("[ERROR] bundle 中缺少 public-key.pem", file=sys.stderr)
        return 1
    shutil.copy2(pub, site / "public-key.pem")

    # 合并元数据：取 canonical（或第一个）机型的 meta.env
    meta_all: dict[str, str] = {}
    for device, root in roots:
        m = parse_env_file(root / "meta.env")
        if m and (not meta_all or device == args.canonical):
            meta_all = m
            if device == args.canonical:
                break
    zwrt_sha = meta_all.get("ZWRT_SHA", "")
    zwrt_ref = meta_all.get("ZWRT_REF", "next")
    kernel_ver = meta_all.get("KERNEL_VERSION", "7.3.10")

    # 找到 host apk 工具与其依赖库
    apk_bin = None
    lib_dir = None
    for _, root in roots:
        cand = root / "tools" / "apk"
        if cand.is_file():
            apk_bin = cand
            cand.chmod(0o755)
            if (root / "tools" / "lib").is_dir():
                lib_dir = root / "tools" / "lib"
            break
    if apk_bin is None:
        print("[ERROR] bundle 中缺少 host apk 工具（tools/apk）", file=sys.stderr)
        return 1

    sign_key = os.environ.get("APK_SIGNING_KEY", "").strip()
    if not sign_key:
        print("[ERROR] 环境变量 APK_SIGNING_KEY 为空，无法签名 packages.adb", file=sys.stderr)
        return 1

    signroot = tmp / "signroot"
    signroot.mkdir()
    shutil.copy2(site / "public-key.pem", signroot / "public-key.pem")
    (signroot / "private-key.pem").write_text(sign_key + "\n", encoding="utf-8")
    (signroot / "private-key.pem").chmod(0o600)

    feed_dirs: list[Path] = []
    for base in (site / "packages" / args.arch, site / "targets" / args.target / "packages"):
        if not base.is_dir():
            continue
        if base.name == "packages" and base.parent.name == args.target.split("/")[-1]:
            if any(base.glob("*.apk")):
                feed_dirs.append(base)
        else:
            for d in sorted(p for p in base.iterdir() if p.is_dir()):
                if any(d.glob("*.apk")):
                    feed_dirs.append(d)
    feed_dirs.sort(key=lambda p: str(p.relative_to(site)))

    env = os.environ.copy()
    if lib_dir is not None:
        env["LD_LIBRARY_PATH"] = f"{lib_dir}:{env.get('LD_LIBRARY_PATH', '')}"

    total_apk = 0
    for d in feed_dirs:
        apks = sorted(p.name for p in d.glob("*.apk"))
        total_apk += len(apks)
        rel = d.relative_to(site)
        print(f"[i] 签名 {rel}: {len(apks)} 个 apk")
        subprocess.run(
            [
                str(apk_bin),
                "mkndx",
                "--root",
                str(signroot),
                "--keys-dir",
                str(signroot),
                "--allow-untrusted",
                "--sign",
                str(signroot / "private-key.pem"),
                "--output",
                "packages.adb",
                *apks,
            ],
            cwd=d,
            env=env,
            check=True,
        )
        subprocess.run(
            [str(apk_bin), "adbdump", "--format", "json", str(d / "packages.adb")],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    if conflicts:
        print(f"[WARN] 跨机型同名包内容不一致 {len(conflicts)} 项，已按优先机型保留：")
        for c in conflicts[:30]:
            print(f"  - {c['path']}（保留 {c['kept_from']}，忽略 {c['ignored_from']}）")
        if len(conflicts) > 30:
            print(f"  ... 其余 {len(conflicts) - 30} 项见 merge-report.json")

    report = {
        "devices": device_order,
        "canonical": args.canonical,
        "feed_count": len(feed_dirs),
        "apk_count": total_apk,
        "copied_unique": copied,
        "deduped": deduped,
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
    }
    (site / "merge-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.meta_out:
        lines = [
            "ready=true",
            f"zwrt_sha={zwrt_sha}",
            f"zwrt_ref={zwrt_ref}",
            f"kernel_version={kernel_ver}",
            f"device_source={'+'.join(device_order)}",
            f"feed_count={len(feed_dirs)}",
            f"apk_count={total_apk}",
            f"conflicts={len(conflicts)}",
        ]
        Path(args.meta_out).write_text("\n".join(lines) + "\n", encoding="utf-8")

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"[OK] 合并完成：{len(feed_dirs)} 个 feed，{total_apk} 个 apk，冲突 {len(conflicts)} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
