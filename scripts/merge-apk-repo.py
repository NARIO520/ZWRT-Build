#!/usr/bin/env python3
"""按机型独立复制 APK feed 目录并各自签名 packages.adb，生成 Pages 站点源目录。

输入：deploy-pages 下载的 ZWRT-PKGS-* artifact，每个内含 pkg-bundle.tar，结构为
  bin/packages/aarch64_cortex-a53/<feed>/*.apk   （用户态 feed）
  bin/targets/<target>/packages/*.apk            （kmod 等 target 包，<target> 取 meta.env 的 TARGET，如 zte/zx279133、zte/zx279132）
  public-key.pem / tools/apk / tools/lib / meta.env

输出：<site>/repos/<机型>/packages/<arch>/<feed>/ 与 <site>/repos/<机型>/targets/<target>/packages/，
      每个目录内 .apk + 重新签名生成的 packages.adb；同时输出 public-key.pem 与 merge-report.json。
发布策略：各机型软件包集合不再跨机型合并，分别复制到对应的 repos/<机型>/ 下并独立签名，
      各机型专属包（base-files、板级脚本、kmod、Wi-Fi 固件等）互不覆盖，设备也只看到本机型的包。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

EXIT_NO_BUNDLES = 3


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
    ap.add_argument("--target", default="zte/zx279133",
                    help="fallback target when meta.env has no TARGET (old bundles)")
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
    for attempt in range(5):
        try:
            site.mkdir(parents=True)
            break
        except FileExistsError:
            # Windows 上 rmtree 后目录可能短暂仍被占用/索引
            if attempt == 4:
                raise
            import time
            time.sleep(0.2)

    tmp = Path(tempfile.mkdtemp(prefix="apk-publish-"))
    roots: list[tuple[str, Path]] = []
    for tp in tar_paths:
        dest = tmp / device_from_artifact_dir(tp.parent.name)
        dest.mkdir(parents=True, exist_ok=True)
        extract_bundle(tp, dest)
        meta = parse_env_file(dest / "meta.env")
        device = meta.get("DEVICE") or device_from_artifact_dir(tp.parent.name)
        roots.append((device, dest))

    roots.sort(key=lambda item: item[0])
    device_order = [d for d, _ in roots]
    print(f"[i] 按机型独立发布 {len(roots)} 个机型软件包：{', '.join(device_order)}（不跨机型合并）")

    per_device: dict[str, dict[str, object]] = {}
    apk_owners: dict[str, set[str]] = defaultdict(set)
    total_apk = 0

    for device, root in roots:
        dest_base = site / "repos" / device
        dev_apk = 0
        dev_feeds: list[str] = []
        # 上游按 SoC 拆分子目标（G7615 V1 在 zte/zx279132，其余在 zte/zx279133），按机型取自己的 target
        dev_target = parse_env_file(root / "meta.env").get("TARGET") or args.target

        arch_root = root / "bin" / "packages" / args.arch
        if arch_root.is_dir():
            for feed_dir in sorted(p for p in arch_root.iterdir() if p.is_dir()):
                apks = sorted(feed_dir.glob("*.apk"))
                if not apks:
                    continue
                dest_dir = dest_base / "packages" / args.arch / feed_dir.name
                dest_dir.mkdir(parents=True, exist_ok=True)
                for apk in apks:
                    shutil.copy2(apk, dest_dir / apk.name)
                    apk_owners[apk.name].add(device)
                dev_feeds.append(str((dest_dir.relative_to(site))))
                dev_apk += len(apks)

        target_root = root / "bin" / "targets" / dev_target / "packages"
        if target_root.is_dir():
            apks = sorted(target_root.glob("*.apk"))
            if apks:
                dest_dir = dest_base / "targets" / dev_target / "packages"
                dest_dir.mkdir(parents=True, exist_ok=True)
                for apk in apks:
                    shutil.copy2(apk, dest_dir / apk.name)
                    apk_owners[apk.name].add(device)
                dev_feeds.append(str(dest_dir.relative_to(site)))
                dev_apk += len(apks)

        dev_feeds.sort()
        per_device[device] = {
            "target": dev_target,
            "feed_count": len(dev_feeds),
            "apk_count": dev_apk,
            "feeds": dev_feeds,
        }
        total_apk += dev_apk

    if total_apk == 0:
        print("[WARN] 发布后没有任何 .apk 文件", file=sys.stderr)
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

    # 构建元数据：优先取 star_sg350h（或第一个）机型的 meta.env
    meta_all: dict[str, str] = {}
    for device, root in roots:
        m = parse_env_file(root / "meta.env")
        if not m:
            continue
        if not meta_all or device == "star_sg350h":
            meta_all = m
        if device == "star_sg350h":
            break
    zwrt_sha = meta_all.get("ZWRT_SHA", "")
    zwrt_ref = meta_all.get("ZWRT_REF", "master")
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

    env = os.environ.copy()
    if lib_dir is not None:
        env["LD_LIBRARY_PATH"] = f"{lib_dir}:{env.get('LD_LIBRARY_PATH', '')}"

    feed_count = 0
    for device in device_order:
        for rel_feed in per_device[device]["feeds"]:
            d = site / rel_feed
            apks = sorted(p.name for p in d.glob("*.apk"))
            if not apks:
                continue
            feed_count += 1
            print(f"[i] 签名 {rel_feed}: {len(apks)} 个 apk")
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

    shared_names = sorted(name for name, owners in apk_owners.items() if len(owners) > 1)
    print(f"[i] 多机型共有的同名包 {len(shared_names)} 个（各机型独立保留，互不覆盖）")

    report = {
        "mode": "per-device",
        "devices": device_order,
        "feed_count": feed_count,
        "apk_count": total_apk,
        "per_device": per_device,
        "shared_package_name_count": len(shared_names),
        "shared_package_names": shared_names[:50],
    }
    (site / "merge-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.meta_out:
        lines = [
            "ready=true",
            f"zwrt_sha={zwrt_sha}",
            f"zwrt_ref={zwrt_ref}",
            f"kernel_version={kernel_ver}",
            f"device_source={'+'.join(device_order)}",
            f"feed_count={feed_count}",
            f"apk_count={total_apk}",
        ]
        Path(args.meta_out).write_text("\n".join(lines) + "\n", encoding="utf-8")

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"[OK] 按机型独立发布完成：{len(device_order)} 个机型、{feed_count} 个 feed、{total_apk} 个 apk")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
