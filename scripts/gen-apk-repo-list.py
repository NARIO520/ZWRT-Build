#!/usr/bin/env python3
"""生成固件内的 /etc/apk/repositories.d/zwrt-builder.list。

按 `--device` 与 `.config` / `tmp/.packageinfo` 推导本机型实际启用的 APK feed，
生成只指向本机型 `repos/<机型>/` 目录的软件源列表，避免 apk update 遇到 404
或误装其它机型的专属包（base-files、板级脚本、kmod、Wi-Fi 固件等）。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

CONFIG_PKG_RE = re.compile(r"^CONFIG_PACKAGE_([^=]+)=[ym]$")


def parse_enabled_packages(config_path: Path) -> set[str]:
    enabled: set[str] = set()
    for raw in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = CONFIG_PKG_RE.match(raw.strip())
        if m:
            enabled.add(m.group(1))
    return enabled


def parse_feed_from_makefile(src_makefile: str) -> str | None:
    parts = Path(src_makefile).parts
    if len(parts) >= 2 and parts[0] == "feeds":
        return parts[1]
    if len(parts) >= 3 and parts[0] == "package" and parts[1] == "feeds":
        return parts[2]
    if len(parts) >= 1 and parts[0] == "package":
        return "base"
    return None


def detect_active_arch_feeds(packageinfo_path: Path, enabled_pkgs: set[str]) -> list[str]:
    """返回 packages/<arch>/ 下至少有一个已启用用户态包的 feed 列表。"""
    feeds: set[str] = set()
    current_makefile = ""
    pkg_name = ""
    category = ""

    def flush_pkg() -> None:
        if not pkg_name or pkg_name not in enabled_pkgs:
            return
        if (
            pkg_name.startswith("kmod-")
            or category == "Kernel modules"
            or current_makefile.startswith("target/linux/")
        ):
            return
        feed = parse_feed_from_makefile(current_makefile)
        if feed:
            feeds.add(feed)

    for raw in packageinfo_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.rstrip("\r\n")
        if not line:
            flush_pkg()
            pkg_name = ""
            category = ""
            continue
        if line.startswith("Source-Makefile:"):
            flush_pkg()
            pkg_name = ""
            category = ""
            current_makefile = line.split(":", 1)[1].strip()
        elif line.startswith("Package:"):
            flush_pkg()
            pkg_name = line.split(":", 1)[1].strip()
            category = ""
        elif line.startswith("Category:"):
            category = line.split(":", 1)[1].strip()

    flush_pkg()
    feeds.add("base")
    return sorted(feeds)


def build_repo_lines(
    base_url: str, device: str, arch_feeds: list[str], target: str, arch: str, include_target: bool
) -> list[str]:
    base = f"{base_url.rstrip('/')}/repos/{device}"
    lines = [
        "# ZWRT-Build 在线 APK 软件源（构建时按机型生成，与官方 distfeeds.list 并存）",
        f"# Portal: {base_url.rstrip('/')}/",
        f"# Device: {device}",
    ]
    for feed in sorted(arch_feeds):
        lines.append(f"{base}/packages/{arch}/{feed}/packages.adb")
    # 只在本机型确实产出 target 包（kmod 等）时写入，避免指向不存在的 packages.adb
    if include_target:
        lines.append(f"{base}/targets/{target}/packages/packages.adb")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zwrt-dir", required=True)
    ap.add_argument("--device", required=True, help="当前机型 Profile 名，用于定位 repos/<device>/")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--target", default="zte/zx279133")
    ap.add_argument("--arch", default="aarch64_cortex-a53")
    ap.add_argument("--config", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    zwrt_dir = Path(args.zwrt_dir)
    config_path = Path(args.config) if args.config else zwrt_dir / ".config"
    packageinfo_path = zwrt_dir / "tmp" / ".packageinfo"
    out_path = Path(args.out) if args.out else zwrt_dir / "files" / "etc" / "apk" / "repositories.d" / "zwrt-builder.list"

    if not config_path.is_file():
        print(f"ERROR: Missing .config at {config_path}", file=sys.stderr)
        return 1

    arch_feeds = ["base", "luci", "packages", "routing"]
    if packageinfo_path.is_file():
        enabled_pkgs = parse_enabled_packages(config_path)
        arch_feeds = detect_active_arch_feeds(packageinfo_path, enabled_pkgs)
        print(f"[i] 从 tmp/.packageinfo 检测到启用 feed: {', '.join(arch_feeds)}")
    else:
        print(f"[WARN] 未找到 {packageinfo_path}，使用保守 feed 列表: {', '.join(arch_feeds)}", file=sys.stderr)

    # 与「收集产物」打包 pkg-bundle.tar 的路径保持一致：只有存在 .apk 才会发布该 target 源
    target_pkg_dir = zwrt_dir / "bin" / "targets" / args.target / "packages"
    has_target_pkgs = target_pkg_dir.is_dir() and any(target_pkg_dir.glob("*.apk"))
    if not has_target_pkgs:
        print(f"[WARN] 未找到 {target_pkg_dir}/*.apk，固件列表不写入 targets 源", file=sys.stderr)

    lines = build_repo_lines(args.base_url, args.device, arch_feeds, args.target, args.arch, has_target_pkgs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_path.chmod(0o644)
    print(f"=== Generated {out_path} (device={args.device}, arch={args.arch}, target={args.target}, feeds={len(arch_feeds)}, target_pkgs={'yes' if has_target_pkgs else 'no'}) ===")
    for line in lines:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
