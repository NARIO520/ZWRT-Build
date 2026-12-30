#!/usr/bin/env python3
"""生成 ZWRT-Build 的 GitHub Pages 门户。

输出（位于 --site-dir）：
  - index.html            仪表盘：版本状态卡片、最新固件下载列表、Release 历史、
                          按机型分标签的 APK 软件源目录表、可搜索包目录树与单包直链
  - releases.json         固件发布元数据（供页面与外部读取）
  - packages-tree.json    按机型分节的 .apk 与 packages.adb 目录树
  - zwrt-builder.list     全部机型 feed 的 packages.adb 地址清单
  - repos/<机型>/zwrt-builder.list  该机型专用的 packages.adb 地址清单
  - <feed_dir>/index.html 每个软件源目录的静态目录页，避免直接访问 404
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024.0 or unit == "GiB":
            return f"{int(size)} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def github_get_json(url: str, token: str | None = None, timeout: int = 15) -> Any | None:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ZWRT-Build-pages-generator",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] GitHub API 请求失败 ({url}): {exc}", file=sys.stderr)
        return None


def extract_upstream_sha(body: str) -> str:
    m = re.search(r"fxfall/ZWRT@([0-9a-fA-F]{7,40})", body or "")
    return m.group(1) if m else ""


def resolve_compiled_slugs(
    profile: str,
    devices: list[dict[str, Any]],
    inventory: list[dict[str, Any]],
) -> list[str]:
    """返回门户要展示的「已编译机型」slug 列表（按 configs 登记顺序）。

    优先解析 --profile（deploy-pages 传入 merge 输出的 device_source，
    形如 star_sg350h+zte_g7615+...）；若为 merged/all 等占位值或没有有效
    机型，则回退到已有 Release 的机型。回退结果为空时返回空列表，由调用方
    决定是否兜底展示全部登记机型。
    """
    known = {d["slug"] for d in devices}
    tokens = [t for t in re.split(r"[+,\s;]+", (profile or "").strip()) if t]
    picked = {t for t in tokens if t in known}
    if picked:
        return [d["slug"] for d in devices if d["slug"] in picked]
    return [r["slug"] for r in inventory if r.get("latest")]


def collect_releases(
    devices: list[dict[str, Any]],
    releases: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从 GitHub Releases 中按机型标签匹配最新固件与最近发布历史。"""
    by_slug = {d["slug"]: d for d in devices}
    fw_releases = [
        r
        for r in releases
        if not r.get("draft")
        and not (r.get("tag_name") or "").lower().startswith("toolchain")
    ]
    fw_releases.sort(key=lambda r: r.get("published_at") or r.get("created_at") or "", reverse=True)

    latest_map: dict[str, dict[str, Any]] = {}
    recent: list[dict[str, Any]] = []

    for rel in fw_releases:
        tag = rel.get("tag_name") or ""
        m = re.match(r"^(?P<slug>.+)-(?P<stamp>[0-9]{6}-[0-9]{4})$", tag)
        if not m:
            continue
        slug = m.group("slug")
        dev = by_slug.get(slug)
        assets = rel.get("assets") or []
        sysupgrade = None
        initramfs = None
        sha256_url = ""
        fw_count = 0
        for a in assets:
            aname = a.get("name") or ""
            aurl = a.get("browser_download_url") or ""
            asize = int(a.get("size") or 0)
            if aname == "sha256sums.txt":
                sha256_url = aurl
            if aname.endswith((".bin", ".itb")):
                fw_count += 1
            if aname.endswith(f"-{slug}-squashfs-sysupgrade.bin"):
                sysupgrade = {
                    "name": aname,
                    "size": asize,
                    "size_human": human_size(asize),
                    "url": aurl,
                }
            elif aname.endswith(f"-{slug}-initramfs.itb"):
                initramfs = {
                    "name": aname,
                    "size": asize,
                    "size_human": human_size(asize),
                    "url": aurl,
                }

        if fw_count == 0:
            continue

        up_sha = extract_upstream_sha(rel.get("body") or "")
        entry = {
            "tag": tag,
            "release_url": rel.get("html_url") or "",
            "published_at": rel.get("published_at") or rel.get("created_at") or "",
            "upstream_sha": up_sha,
            "sha256_url": sha256_url,
            "sysupgrade": sysupgrade,
            "initramfs": initramfs,
        }

        if dev is not None and slug not in latest_map:
            latest_map[slug] = entry

        if len(recent) < 12:
            recent.append(
                {
                    "tag": tag,
                    "title": rel.get("name") or tag,
                    "url": rel.get("html_url") or "",
                    "published_at": entry["published_at"],
                    "upstream_sha": up_sha,
                    "firmware_count": fw_count,
                    "sha256_url": sha256_url,
                }
            )

    inventory: list[dict[str, Any]] = []
    for d in devices:
        inventory.append(
            {
                "slug": d["slug"],
                "name": d["name"],
                "category": d["category"],
                "wifi_variant": d.get("wifi", "none"),
                "wifi_capable": d.get("wifi", "none") != "none",
                "has_sysupgrade": bool(d.get("has_sysupgrade", True)),
                "tested": bool(d.get("tested", False)),
                "note": d.get("note", ""),
                "latest": latest_map.get(d["slug"]),
            }
        )
    return inventory, recent


def _is_system_feed(rel: str) -> bool:
    """判断目录相对路径是否位于 packages/<arch>/base（基础系统包 feed）。"""
    parts = rel.split("/")
    if "packages" not in parts:
        return False
    idx = parts.index("packages")
    return len(parts) > idx + 2 and parts[idx + 2] == "base"


def scan_device_tree(device: str, device_dir: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """扫描单个机型的 repos/<device>/ 目录，返回其目录树节点与 feed 列表。"""
    feeds: list[dict[str, Any]] = []
    rel_root = f"repos/{device}"

    def scan_dir(path: Path, rel: str) -> dict[str, Any] | None:
        children_dirs: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        total_files = 0
        total_bytes = 0
        for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.name in ("index.html", "merge-report.json", "zwrt-builder.list"):
                continue
            item_rel = f"{rel}/{item.name}" if rel else item.name
            if item.is_dir():
                sub = scan_dir(item, item_rel)
                if sub is not None:
                    children_dirs.append(sub)
                    total_files += sub["file_count"]
                    total_bytes += sub["total_bytes"]
            elif item.is_file() and (item.name.endswith(".apk") or item.name == "packages.adb"):
                st = item.stat()
                files.append(
                    {
                        "name": item.name,
                        "path": item_rel,
                        "size": st.st_size,
                        "size_human": human_size(st.st_size),
                        "is_apk": item.name.endswith(".apk"),
                    }
                )
                total_files += 1
                total_bytes += st.st_size

        if total_files == 0:
            return None

        if any(f["name"] == "packages.adb" for f in files):
            apk_cnt = sum(1 for f in files if f["is_apk"])
            feeds.append(
                {
                    "device": device,
                    "dir": rel,
                    "index_path": f"{rel}/packages.adb",
                    "browse_path": f"{rel}/index.html",
                    "apk_count": apk_cnt,
                    "total_bytes": total_bytes,
                    "total_human": human_size(total_bytes),
                }
            )

        return {
            "name": path.name,
            "path": rel,
            "file_count": total_files,
            "total_bytes": total_bytes,
            "total_human": human_size(total_bytes),
            "dirs": children_dirs,
            "files": files,
            # base feed 为基础系统包（busybox/dnsmasq/base-files 等），门户目录树默认过滤隐藏，
            # 勾选「显示基础系统包」后显示；路径形如 repos/<机型>/packages/<arch>/base
            "system": _is_system_feed(rel),
        }

    root_dirs: list[dict[str, Any]] = []
    grand_files = 0
    grand_bytes = 0
    for top in ("packages", "targets"):
        p = device_dir / top
        if p.is_dir():
            node = scan_dir(p, f"{rel_root}/{top}")
            if node is not None:
                root_dirs.append(node)
                grand_files += node["file_count"]
                grand_bytes += node["total_bytes"]

    if grand_files == 0:
        return None, []
    feeds.sort(key=lambda x: x["dir"])
    node = {
        "name": device,
        "path": rel_root,
        "file_count": grand_files,
        "total_bytes": grand_bytes,
        "total_human": human_size(grand_bytes),
        "dirs": root_dirs,
        "files": [],
    }
    return node, feeds


def build_package_tree(site_dir: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], list[str]]:
    """按机型扫描 repos/<机型>/，返回按机型分节的目录树、按机型的 feed 表与机型顺序。"""
    tree_by_device: dict[str, dict[str, Any]] = {}
    feeds_by_device: dict[str, list[dict[str, Any]]] = {}
    device_order: list[str] = []
    repos_dir = site_dir / "repos"
    if repos_dir.is_dir():
        for dev_dir in sorted(p for p in repos_dir.iterdir() if p.is_dir()):
            node, feeds = scan_device_tree(dev_dir.name, dev_dir)
            if node is None:
                continue
            tree_by_device[dev_dir.name] = node
            feeds_by_device[dev_dir.name] = feeds
            device_order.append(dev_dir.name)

    grand_files = sum(n["file_count"] for n in tree_by_device.values())
    grand_bytes = sum(n["total_bytes"] for n in tree_by_device.values())
    tree = {
        "file_count": grand_files,
        "total_bytes": grand_bytes,
        "total_human": human_size(grand_bytes),
        "device_order": device_order,
        "devices": tree_by_device,
    }
    return tree, feeds_by_device, device_order


def write_directory_indexes(site_dir: Path, node: dict[str, Any]) -> None:
    for sub in node.get("dirs", []):
        write_directory_indexes(site_dir, sub)
    files = node.get("files", [])
    rel = node.get("path", "")
    if not rel or not files:
        return
    out_path = site_dir / rel / "index.html"
    depth = len(rel.split("/"))
    home_rel = "../" * depth + "index.html"
    rows = []
    for f in files:
        fname = html.escape(f["name"])
        badge = '<span class="b-apk">APK</span>' if f["is_apk"] else '<span class="b-idx">INDEX</span>'
        rows.append(
            f'<tr><td>{badge} <a href="{fname}" download>{fname}</a></td>'
            f'<td class="sz">{html.escape(f["size_human"])}</td>'
            f'<td><a class="dl" href="{fname}" download>下载</a></td></tr>'
        )
    page = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Index of /__REL__ — ZWRT-Build</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 980px; margin: 2rem auto; padding: 0 1rem; color: #1f2328; line-height: 1.5; }
    h1 { font-size: 1.35rem; border-bottom: 1px solid #d0d7de; padding-bottom: .4rem; }
    a { color: #0969da; text-decoration: none; }
    a:hover { text-decoration: underline; }
    table { width: 100%; border-collapse: collapse; margin-top: 1rem; font-size: .92rem; }
    th, td { border-bottom: 1px solid #eaeef2; padding: .45rem .6rem; text-align: left; }
    th { background: #f6f8fa; }
    .sz { color: #57606a; white-space: nowrap; font-variant-numeric: tabular-nums; }
    .b-apk, .b-idx { display: inline-block; font-size: .7rem; padding: .05rem .35rem; border-radius: 4px; margin-right: .35rem; font-weight: 600; }
    .b-apk { background: #ddf4ff; color: #0969da; }
    .b-idx { background: #fff8c5; color: #9a6700; }
    .dl { font-size: .85rem; }
    .bar { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; }
    input { padding: .4rem .65rem; border: 1px solid #d0d7de; border-radius: 6px; width: 260px; max-width: 100%; }
  </style>
</head>
<body>
  <div class="bar">
    <h1><code>/__REL__/</code> (__COUNT__ 个文件 · __TOTAL__)</h1>
    <div><a href="__HOME__">← 返回首页</a></div>
  </div>
  <input id="q" type="search" placeholder="筛选当前目录文件名..." autocomplete="off">
  <table>
    <thead><tr><th>文件名</th><th>大小</th><th>操作</th></tr></thead>
    <tbody id="tb">__ROWS__</tbody>
  </table>
  <script>
    const q = document.getElementById('q');
    const trs = Array.from(document.querySelectorAll('#tb tr'));
    q.addEventListener('input', () => {
      const v = q.value.trim().toLowerCase();
      for (const tr of trs) tr.style.display = !v || tr.textContent.toLowerCase().includes(v) ? '' : 'none';
    });
  </script>
</body>
</html>
"""
    page = (
        page.replace("__REL__", html.escape(rel))
        .replace("__COUNT__", str(len(files)))
        .replace("__TOTAL__", html.escape(node["total_human"]))
        .replace("__HOME__", home_rel)
        .replace("__ROWS__", "".join(rows))
    )
    out_path.write_text(page, encoding="utf-8")


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ZWRT-Build — 最新固件与 APK 软件源</title>
  <style>
    :root {
      --bg: #ffffff; --bg-alt: #f6f8fa; --border: #d0d7de; --text: #1f2328; --muted: #57606a;
      --accent: #0969da; --ok-bg: #dafbe1; --ok-fg: #1a7f37;
      --warn-bg: #fff8c5; --warn-fg: #9a6700; --warn-bd: #d4a72c;
      --mt76-bg: #ddf4ff; --mt76-fg: #0969da;
      --tag-bg: #eff1f3; --tag-fg: #424a53;
    }
    * { box-sizing: border-box; }
    body {
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 1140px; margin: 0 auto; padding: 1.5rem 1rem 3.5rem;
      color: var(--text); background: var(--bg); line-height: 1.55;
    }
    header { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: .75rem; border-bottom: 1px solid var(--border); padding-bottom: .75rem; }
    h1 { margin: 0; font-size: 1.65rem; }
    h2 { margin: 2rem 0 .75rem; font-size: 1.25rem; border-bottom: 1px solid var(--border); padding-bottom: .35rem; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: .5rem; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    code, pre, .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
    code { background: var(--bg-alt); padding: .12rem .35rem; border-radius: 5px; font-size: .88em; }
    pre { background: var(--bg-alt); border: 1px solid var(--border); border-radius: 8px; padding: .85rem 1rem; overflow-x: auto; font-size: .88rem; position: relative; }
    .muted { color: var(--muted); font-size: .9rem; }
    .notice { background: var(--warn-bg); border: 1px solid var(--warn-bd); border-radius: 8px; padding: .85rem 1rem; margin: 1rem 0; font-size: .94rem; }
    .notice-info { background: var(--mt76-bg); border: 1px solid #b6d7ff; border-radius: 8px; padding: .75rem 1rem; margin: .75rem 0 1rem; font-size: .94rem; }
    .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: .85rem; margin: 1rem 0; }
    .card { background: var(--bg-alt); border: 1px solid var(--border); border-radius: 8px; padding: .85rem 1rem; }
    .card-title { font-size: .78rem; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); margin-bottom: .35rem; font-weight: 600; }
    .card-val { font-size: 1rem; font-weight: 600; display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; }
    .card-sub { font-size: .82rem; color: var(--muted); margin-top: .3rem; word-break: break-word; }
    .badge { display: inline-block; padding: .1rem .45rem; border-radius: 999px; font-size: .75rem; font-weight: 600; vertical-align: middle; white-space: nowrap; }
    .b-ok { background: var(--ok-bg); color: var(--ok-fg); }
    .b-warn { background: var(--warn-bg); color: var(--warn-fg); }
    .b-mt76 { background: var(--mt76-bg); color: var(--mt76-fg); }
    .b-tag { background: var(--tag-bg); color: var(--tag-fg); }
    .toolbar { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin: .75rem 0; }
    .btn {
      display: inline-flex; align-items: center; gap: .3rem;
      padding: .35rem .7rem; border: 1px solid var(--border); border-radius: 6px;
      background: #fff; color: var(--text); font-size: .84rem; cursor: pointer; font-weight: 500;
    }
    .btn:hover { background: var(--bg-alt); text-decoration: none; }
    .btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
    .btn-sm { padding: .18rem .5rem; font-size: .78rem; }
    .btn-dl { background: #f0f7ff; border-color: #b6d7ff; color: #0550ae; }
    .btn-dl:hover { background: #ddf0ff; }
    input[type="search"] {
      padding: .42rem .75rem; border: 1px solid var(--border); border-radius: 6px;
      font-size: .9rem; min-width: 240px; flex: 1 1 260px; max-width: 420px;
    }
    .table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; }
    table { width: 100%; border-collapse: collapse; font-size: .9rem; }
    th, td { padding: .55rem .7rem; border-bottom: 1px solid #eaeef2; text-align: left; vertical-align: top; }
    th { background: var(--bg-alt); font-weight: 600; white-space: nowrap; }
    tr:last-child td { border-bottom: none; }
    tr.row-primary { background: #f6fffa; }
    .dl-group { display: flex; flex-wrap: wrap; gap: .35rem; }
    .tree-box { border: 1px solid var(--border); border-radius: 8px; padding: .6rem .85rem; background: #fff; }
    details.tree-dir { margin: .25rem 0; }
    details.tree-dir > summary {
      cursor: pointer; padding: .3rem .4rem; border-radius: 6px; list-style: none;
      display: flex; align-items: center; gap: .45rem; font-weight: 600; user-select: none;
    }
    details.tree-dir > summary::-webkit-details-marker { display: none; }
    details.tree-dir > summary:hover { background: var(--bg-alt); }
    details.tree-dir > summary::before { content: "▸"; display: inline-block; width: 1rem; color: var(--muted); transition: transform .12s; }
    details.tree-dir[open] > summary::before { transform: rotate(90deg); }
    .tree-children { margin-left: 1.25rem; border-left: 1px dashed #d8dee4; padding-left: .75rem; }
    .tree-file {
      display: flex; align-items: center; justify-content: space-between; gap: .6rem;
      padding: .26rem .45rem; border-radius: 5px; font-size: .86rem;
    }
    .tree-file:hover { background: var(--bg-alt); }
    .tree-file-left { display: flex; align-items: center; gap: .45rem; min-width: 0; overflow: hidden; }
    .tree-file-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .tree-file-right { display: flex; align-items: center; gap: .45rem; flex-shrink: 0; }
    .tree-empty { padding: 1.2rem; text-align: center; color: var(--muted); }
    mark { background: #fff0a8; padding: 0 2px; border-radius: 2px; }
    details.recent-box { margin-top: .85rem; border: 1px solid var(--border); border-radius: 8px; padding: .5rem .85rem; }
    details.recent-box > summary { cursor: pointer; font-weight: 600; padding: .2rem 0; }
    .copy-toast { position: fixed; bottom: 1.25rem; right: 1.25rem; background: #1f2328; color: #fff; padding: .5rem .9rem; border-radius: 6px; font-size: .85rem; opacity: 0; pointer-events: none; transition: opacity .2s; z-index: 99; }
    .copy-toast.show { opacity: 1; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>ZWRT-Build 固件中心与在线 APK 软件源</h1>
      <div class="muted">基于 <a href="https://github.com/__UPSTREAM_REPO__/tree/__UPSTREAM_BRANCH__">__UPSTREAM_REPO__@__UPSTREAM_BRANCH__</a> · ImmortalWrt 25.12 · Linux <code>__KERNEL_VER__</code> · <code>aarch64_cortex-a53</code></div>
    </div>
    <div class="toolbar" style="margin:0">
      <a class="btn" href="https://github.com/__BUILDER_REPO__">GitHub 仓库</a>
      <a class="btn" href="https://github.com/__BUILDER_REPO__/releases">全部 Releases</a>
      <a class="btn" href="https://github.com/__BUILDER_REPO__/actions">Actions 构建记录</a>
    </div>
  </header>

  <div class="notice">
    <strong>刷机提示：</strong>本仓库固件均由 GitHub Actions 自动云编译产出（上游 <code>__UPSTREAM_REPO__@__UPSTREAM_BRANCH__</code>），共 <strong>__DEVICE_COUNT__</strong> 款 ZWRT 机型，__NOTICE_DEVICE_TEXT__。刷机前请务必核对机型、备份原厂固件与配置，并确认可自行救砖。
  </div>

  <div class="notice-info">
    <strong>在线 APK 软件源：</strong>固件内置 <code>/etc/apk/repositories.d/zwrt-builder.list</code> 与签名公钥 <code>/etc/apk/keys/public-key.pem</code>，按机型独立、按 feed 分目录提供本机型的编译产物（含 kmod 内核模块），与官方源并存。
  </div>

  <!-- 1. Build & Remote Commit SHA Cards -->
  <section class="cards" aria-label="构建与远程版本状态">
    <div class="card">
      <div class="card-title">当前编译上游 Commit (__UPSTREAM_REPO__@__UPSTREAM_BRANCH__)</div>
      <div class="card-val">
        <a href="https://github.com/__UPSTREAM_REPO__/commit/__ZWRT_SHA__" title="__ZWRT_SHA__"><code>__ZWRT_SHORT__</code></a>
        <span class="badge b-mt76">__UPSTREAM_BRANCH__</span>
        <span class="badge b-tag">Linux __KERNEL_VER__</span>
      </div>
      <div class="card-sub">完整 SHA：<code>__ZWRT_SHA__</code><br>页面生成时间：<span id="build-time" data-iso="__BUILT_AT__">__BUILT_AT_DISPLAY__</span></div>
    </div>

    <div class="card">
      <div class="card-title">远程上游最新 Commit (__UPSTREAM_REPO__@__UPSTREAM_BRANCH__)</div>
      <div class="card-val">
        <a id="remote-sha-link" href="https://github.com/__UPSTREAM_REPO__/commit/__REMOTE_SHA_OR_ZWRT__"><code id="remote-sha-short">__REMOTE_SHORT__</code></a>
        <span id="remote-sync-badge" class="badge b-tag">检查中...</span>
        <button id="refresh-remote" class="btn btn-sm" type="button" title="从 GitHub API 实时刷新">刷新</button>
      </div>
      <div class="card-sub" id="remote-sha-detail">部署快照 SHA：<code>__REMOTE_SHA_OR_NONE__</code></div>
    </div>

    <div class="card">
      <div class="card-title">当前编译工作流 Commit (__BUILDER_REPO__)</div>
      <div class="card-val">
        <a href="https://github.com/__BUILDER_REPO__/commit/__BUILDER_SHA__" title="__BUILDER_SHA__"><code>__BUILDER_SHORT__</code></a>
        <span class="badge b-tag">__BUILDER_REF__</span>
        <a class="badge b-mt76" href="__RUN_URL__">Run #__RUN_ID__</a>
      </div>
      <div class="card-sub">完整 SHA：<code>__BUILDER_SHA_OR_NA__</code><br>APK 来源机型：<code>__DEVICE_SOURCE__</code></div>
    </div>
  </section>

  <!-- 2. Latest Firmware Matrix -->
  <h2>
    <span>最新固件下载（共 __DEVICE_COUNT__ 款 ZWRT 设备）</span>
    <span class="muted" id="fw-summary-count">加载中...</span>
  </h2>

  <div class="toolbar">
    <input id="fw-search" type="search" placeholder="搜索机型名称或 profile..." autocomplete="off">
  </div>

  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>设备 / Profile</th>
          <th>驱动与实测状态</th>
          <th>最新固件直链下载</th>
          <th>来源 Release / 上游 Commit</th>
        </tr>
      </thead>
      <tbody id="fw-tbody">
        <tr><td colspan="4" class="tree-empty">正在加载最新固件列表...</td></tr>
      </tbody>
    </table>
  </div>

  <details class="recent-box">
    <summary>查看最近发布的固件 Release 历史</summary>
    <div class="table-wrap" style="margin-top:.6rem">
      <table>
        <thead><tr><th>Release Tag</th><th>上游 Commit</th><th>固件文件数</th><th>发布时间</th><th>校验文件</th></tr></thead>
        <tbody id="recent-releases-tbody">
          <tr><td colspan="5" class="tree-empty">加载中...</td></tr>
        </tbody>
      </table>
    </div>
  </details>

  <!-- 3. Online APK Software Repository (per device) -->
  <h2>
    <span>在线 APK 软件源（按机型独立，编译时已预置到固件）</span>
    <span class="muted" id="repo-apk-count">共 __TOTAL_APKS__ 个 <code>.apk</code></span>
  </h2>
  <p class="muted" style="margin:.25rem 0 .6rem">
    每个机型拥有独立的 <code>repos/&lt;机型&gt;/</code> 软件源，固件只指向本机型的 <code>/etc/apk/repositories.d/zwrt-builder.list</code> 与签名公钥 <code>/etc/apk/keys/public-key.pem</code>，刷入后直接运行 <code>apk update</code> 即可安装（含 kmod 内核模块，各机型专属包互不覆盖）。
  </p>
  <div class="toolbar" id="device-tabs">__DEVICE_TABS__</div>
  <div class="toolbar" style="margin-bottom:.4rem">
    <button class="btn btn-sm" type="button" data-copy="apk update">复制更新命令</button>
    <button class="btn btn-sm" id="btn-copy-reset" type="button" data-copy="wget -qO /etc/apk/repositories.d/zwrt-builder.list __BASE_URL__/__REPO_LIST__ &amp;&amp; apk update">复制重置软件源命令</button>
    <a class="btn btn-sm" id="link-repo-list" href="__REPO_LIST__" download>下载 zwrt-builder.list</a>
    <a class="btn btn-sm" href="releases.json">releases.json</a>
    <a class="btn btn-sm" href="packages-tree.json">packages-tree.json</a>
    <a class="btn btn-sm" href="merge-report.json">merge-report.json</a>
  </div>
  <pre># 固件已内置本机型软件源与公钥，刷机后直接更新并按需安装：
apk update

# 如需手动覆盖/更新本机型软件源列表：
wget -qO /etc/apk/repositories.d/zwrt-builder.list <span id="repo-reset-url">__BASE_URL__/__REPO_LIST__</span> &amp;&amp; apk update</pre>

  <div class="table-wrap">
    <table>
      <thead><tr><th>软件源目录（点击直接浏览）</th><th>索引文件</th><th>APK 数量</th><th>总大小</th></tr></thead>
      <tbody id="feed-rows-tbody">__FEED_ROWS__</tbody>
    </table>
  </div>

  <!-- 4. Interactive Package Directory Tree (grouped by device) -->
  <h2>
    <span>包目录树（按机型分类 · 单个包直接下载）</span>
    <span class="muted" id="tree-stats">加载中...</span>
  </h2>

  <div class="toolbar" id="tree-device-tabs">__TREE_DEVICE_TABS__</div>

  <div class="toolbar">
    <input id="pkg-search" type="search" placeholder="搜索包名或路径（按 / 聚焦，如 prism、lumen、kmod-fs、ddns）..." autocomplete="off">
    <button class="btn btn-sm" id="btn-expand-all" type="button">展开全部</button>
    <button class="btn btn-sm" id="btn-collapse-all" type="button">折叠全部</button>
    <label class="muted" style="display:inline-flex;align-items:center;gap:.3rem;cursor:pointer">
      <input type="checkbox" id="chk-apk-only" checked> 仅显示 <code>.apk</code>
    </label>
    <label class="muted" style="display:inline-flex;align-items:center;gap:.3rem;cursor:pointer">
      <input type="checkbox" id="chk-show-system"> 显示基础系统包（base feed）
    </label>
  </div>

  <div class="tree-box" id="pkg-tree">
    <div class="tree-empty">正在加载包目录树...</div>
  </div>

  <div class="copy-toast" id="toast">已复制到剪贴板</div>

  <script>
    const SITE_META = __SITE_META_JSON__;
    const BASE_URL = __BASE_URL_JSON__;
    const REPO_DATA = __REPO_DATA_JSON__;

    function escHtml(s) {
      return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function fmtBytes(n) {
      let v = Number(n) || 0;
      const units = ['B', 'KiB', 'MiB', 'GiB'];
      for (let i = 0; i < units.length; i++) {
        if (v < 1024 || i === units.length - 1) {
          return i === 0 ? `${Math.trunc(v)} B` : `${v.toFixed(2)} ${units[i]}`;
        }
        v /= 1024;
      }
      return `${v} B`;
    }

    function fmtLocalTime(iso) {
      if (!iso) return '-';
      const d = new Date(iso);
      if (isNaN(d.getTime())) return iso;
      return d.toLocaleString(undefined, { hour12: false });
    }

    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(el._t);
      el._t = setTimeout(() => el.classList.remove('show'), 1800);
    }

    async function copyText(txt, label) {
      try {
        await navigator.clipboard.writeText(txt);
        showToast(label || '已复制到剪贴板');
      } catch {
        prompt('请手动复制:', txt);
      }
    }

    document.querySelectorAll('[data-copy]').forEach(btn => {
      btn.addEventListener('click', () => copyText(btn.getAttribute('data-copy'), '已复制命令'));
    });

    const bt = document.getElementById('build-time');
    if (bt && bt.dataset.iso) bt.textContent = fmtLocalTime(bt.dataset.iso);

    // --- 1. Live Remote Commit SHA Check ---
    function updateRemoteCard(remoteSha, msg, dateIso, isLive) {
      const link = document.getElementById('remote-sha-link');
      const shortEl = document.getElementById('remote-sha-short');
      const badge = document.getElementById('remote-sync-badge');
      const detail = document.getElementById('remote-sha-detail');

      if (!remoteSha) {
        shortEl.textContent = '未知';
        badge.className = 'badge b-tag';
        badge.textContent = '无法获取';
        return;
      }
      const shortSha = remoteSha.slice(0, 8);
      link.href = `https://github.com/${SITE_META.upstream_repo}/commit/${remoteSha}`;
      shortEl.textContent = shortSha;

      const cur = SITE_META.zwrt_sha || '';
      if (cur && (remoteSha === cur || remoteSha.startsWith(cur) || cur.startsWith(remoteSha))) {
        badge.className = 'badge b-ok';
        badge.textContent = isLive ? '与远程最新一致' : '部署时一致';
      } else {
        badge.className = 'badge b-warn';
        badge.textContent = '上游有新提交';
      }

      let lines = [];
      lines.push(`完整 SHA：<code>${escHtml(remoteSha)}</code>`);
      if (msg) lines.push(`最新提交：${escHtml(msg.split('\n')[0].slice(0, 80))}`);
      if (dateIso) lines.push(`提交时间：${escHtml(fmtLocalTime(dateIso))}`);
      if (cur && remoteSha !== cur) {
        lines.push(`<a href="https://github.com/${SITE_META.upstream_repo}/compare/${cur.slice(0,8)}...${shortSha}">查看差异 Compare →</a>`);
      }
      detail.innerHTML = lines.join('<br>');
    }

    async function fetchRemoteHead() {
      const badge = document.getElementById('remote-sync-badge');
      badge.className = 'badge b-tag';
      badge.textContent = '实时查询中...';
      try {
        const branch = SITE_META.upstream_branch || 'master';
        const resp = await fetch(`https://api.github.com/repos/${SITE_META.upstream_repo}/commits/${encodeURIComponent(branch)}`, {
          headers: { 'Accept': 'application/vnd.github+json' }
        });
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const data = await resp.json();
        updateRemoteCard(data.sha, data.commit?.message || '', data.commit?.committer?.date || '', true);
      } catch {
        updateRemoteCard(SITE_META.remote_zwrt_sha || '', SITE_META.remote_zwrt_msg || '', SITE_META.remote_zwrt_date || '', false);
      }
    }

    document.getElementById('refresh-remote').addEventListener('click', fetchRemoteHead);
    updateRemoteCard(SITE_META.remote_zwrt_sha || '', SITE_META.remote_zwrt_msg || '', SITE_META.remote_zwrt_date || '', false);
    fetchRemoteHead();

    // --- 2. Latest Firmware Table（仅保留机型名称 / profile 搜索） ---
    let FW_DATA = [];

    function renderFirmwareTable() {
      const tbody = document.getElementById('fw-tbody');
      const q = document.getElementById('fw-search').value.trim().toLowerCase();
      const filtered = FW_DATA.filter(row => {
        if (q) {
          const hay = `${row.name} ${row.slug}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      const readyCount = filtered.filter(r => r.latest && (r.latest.sysupgrade || r.latest.initramfs)).length;
      document.getElementById('fw-summary-count').textContent = `显示 ${filtered.length} 项（已发布 ${readyCount} 项）`;

      if (!filtered.length) {
        tbody.innerHTML = '<tr><td colspan="4" class="tree-empty">没有匹配的机型。</td></tr>';
        return;
      }

      tbody.innerHTML = filtered.map(row => {
        const cls = row.tested ? ' class="row-primary"' : '';
        const badges = [];
        if (row.tested) {
          badges.push('<span class="badge b-ok">已实机验证</span>');
        } else {
          badges.push('<span class="badge b-warn">未实机验证</span>');
        }
        if (row.wifi_variant === 'mt76') {
          badges.push('<span class="badge b-mt76">开源 mt76</span>');
        } else if (row.wifi_variant === 'ath12k') {
          badges.push('<span class="badge b-mt76">开源 ath12k (Wi-Fi 7)</span>');
        } else {
          badges.push('<span class="badge b-tag">无 Wi-Fi</span>');
        }

        let dlHtml = '<span class="muted">暂未发布（可在 Actions 手动触发）</span>';
        let relHtml = '<span class="muted">—</span>';

        if (row.latest && (row.latest.sysupgrade || row.latest.initramfs)) {
          const btns = [];
          if (row.latest.sysupgrade) {
            const s = row.latest.sysupgrade;
            btns.push(`<a class="btn btn-sm btn-dl" href="${escHtml(s.url)}" title="${escHtml(s.name)}">⬇ sysupgrade.bin (${escHtml(s.size_human)})</a>`);
          } else if (!row.has_sysupgrade) {
            btns.push('<span class="badge b-tag">仅 initramfs</span>');
          }
          if (row.latest.initramfs) {
            const i = row.latest.initramfs;
            btns.push(`<a class="btn btn-sm" href="${escHtml(i.url)}" title="${escHtml(i.name)}">⬇ initramfs.itb (${escHtml(i.size_human)})</a>`);
          }
          dlHtml = `<div class="dl-group">${btns.join('')}</div>`;

          const shaBadge = row.latest.upstream_sha
            ? `<a href="https://github.com/${SITE_META.upstream_repo}/commit/${escHtml(row.latest.upstream_sha)}"><code>${escHtml(row.latest.upstream_sha.slice(0,8))}</code></a>`
            : '';
          relHtml = `<div><a href="${escHtml(row.latest.release_url)}"><code>${escHtml(row.latest.tag)}</code></a> ${shaBadge}</div>`
            + `<div class="muted">${escHtml(fmtLocalTime(row.latest.published_at))}</div>`;
        }

        return `<tr${cls}>`
          + `<td><div><strong>${escHtml(row.name)}</strong></div><div class="muted"><code>${escHtml(row.slug)}</code> · ${escHtml(row.note)}</div></td>`
          + `<td><div class="dl-group">${badges.join('')}</div></td>`
          + `<td>${dlHtml}</td>`
          + `<td>${relHtml}</td>`
          + `</tr>`;
      }).join('');
    }

    document.getElementById('fw-search').addEventListener('input', renderFirmwareTable);

    fetch('releases.json')
      .then(r => r.json())
      .then(data => {
        FW_DATA = data.inventory || [];
        renderFirmwareTable();
        const rec = data.recent_releases || [];
        const rtb = document.getElementById('recent-releases-tbody');
        if (!rec.length) {
          rtb.innerHTML = '<tr><td colspan="5" class="tree-empty">暂无历史固件 Release。</td></tr>';
        } else {
          rtb.innerHTML = rec.map(r => `<tr>`
            + `<td><a href="${escHtml(r.url)}"><code>${escHtml(r.tag)}</code></a></td>`
            + `<td>${r.upstream_sha ? `<a href="https://github.com/${SITE_META.upstream_repo}/commit/${escHtml(r.upstream_sha)}"><code>${escHtml(r.upstream_sha.slice(0,8))}</code></a>` : '-'}</td>`
            + `<td>${r.firmware_count}</td>`
            + `<td class="muted">${escHtml(fmtLocalTime(r.published_at))}</td>`
            + `<td>${r.sha256_url ? `<a href="${escHtml(r.sha256_url)}">sha256sums.txt</a>` : '-'}</td>`
            + `</tr>`).join('');
        }
      })
      .catch(() => {
        document.getElementById('fw-tbody').innerHTML = '<tr><td colspan="4" class="tree-empty">无法加载 releases.json</td></tr>';
      });

    // --- 3. Per-device APK Repositories & Interactive Package Directory Tree ---
    let PACKAGE_TREE_DATA = null;
    let PKG_TREE = null;
    let ACTIVE_DEVICE = REPO_DATA.device_order?.[0] || REPO_DATA.devices?.[0] || '';

    function feedRowsHtml(feeds) {
      return feeds.map(f =>
        `<tr><td><a href="${escHtml(f.browse_path)}"><code>${escHtml(f.dir)}/</code></a></td>`
        + `<td><a href="${escHtml(f.index_path)}" download><code>packages.adb</code></a></td>`
        + `<td>${f.apk_count}</td>`
        + `<td class="mono">${escHtml(f.total_human)}</td></tr>`
      ).join('');
    }

    function selectRepoDevice(device) {
      if (!device || !REPO_DATA.devices.includes(device)) return;
      ACTIVE_DEVICE = device;
      document.querySelectorAll('[data-repo-device]').forEach(b => {
        b.classList.toggle('active', b.dataset.repoDevice === device);
      });
      const feeds = REPO_DATA.feeds[device] || [];
      const apkTotal = feeds.reduce((a, f) => a + f.apk_count, 0);
      document.getElementById('repo-apk-count').innerHTML = `${apkTotal} 个 <code>.apk</code>`;
      document.getElementById('feed-rows-tbody').innerHTML = feedRowsHtml(feeds);
      const listPath = `repos/${device}/zwrt-builder.list`;
      document.getElementById('btn-copy-reset').setAttribute(
        'data-copy', `wget -qO /etc/apk/repositories.d/zwrt-builder.list ${BASE_URL}/${listPath} && apk update`
      );
      document.getElementById('link-repo-list').setAttribute('href', listPath);
      document.getElementById('repo-reset-url').textContent = `${BASE_URL}/${listPath}`;
    }

    document.querySelectorAll('[data-repo-device]').forEach(btn => {
      btn.addEventListener('click', () => selectRepoDevice(btn.dataset.repoDevice));
    });

    function highlight(text, q) {
      const safe = escHtml(text);
      if (!q) return safe;
      const idx = text.toLowerCase().indexOf(q);
      if (idx < 0) return safe;
      return escHtml(text.slice(0, idx)) + '<mark>' + escHtml(text.slice(idx, idx + q.length)) + '</mark>' + escHtml(text.slice(idx + q.length));
    }

    function filterNode(node, q, apkOnly, showSystem) {
      // 基础系统包（base feed）默认过滤隐藏，勾选「显示基础系统包」后显示
      if (node.system && !showSystem) return null;
      const matchedDirs = [];
      let bytes = 0;
      for (const d of (node.dirs || [])) {
        const sub = filterNode(d, q, apkOnly, showSystem);
        if (sub) {
          matchedDirs.push(sub);
          bytes += sub._bytes;
        }
      }
      const matchedFiles = (node.files || []).filter(f => {
        if (apkOnly && !f.is_apk) return false;
        if (!q) return true;
        return f.name.toLowerCase().includes(q) || f.path.toLowerCase().includes(q);
      });
      for (const f of matchedFiles) bytes += (f.size || 0);
      const count = matchedFiles.length + matchedDirs.reduce((a, b) => a + b._count, 0);
      if (count === 0) return null;
      return { ...node, dirs: matchedDirs, files: matchedFiles, _count: count, _bytes: bytes };
    }

    // 统计 system 子树内按当前 apkOnly（及可选搜索词 q）本应显示的条目数量
    function countSystemFiles(node, apkOnly, q) {
      if (node.system) {
        let n = 0;
        const walk = sub => {
          for (const f of (sub.files || [])) {
            if (apkOnly && !f.is_apk) continue;
            if (q && !(f.name.toLowerCase().includes(q) || f.path.toLowerCase().includes(q))) continue;
            n += 1;
          }
          (sub.dirs || []).forEach(walk);
        };
        walk(node);
        return n;
      }
      let n = 0;
      for (const d of (node.dirs || [])) n += countSystemFiles(d, apkOnly, q);
      return n;
    }

    function renderDirHtml(node, q, defaultOpen, showSystem) {
      const openAttr = (q || defaultOpen || (node.system && showSystem)) ? ' open' : '';
      const dirsHtml = (node.dirs || []).map(d => renderDirHtml(d, q, defaultOpen && !d.files?.length, showSystem)).join('');
      const filesHtml = (node.files || []).map(f => {
        const absUrl = `${BASE_URL}/${f.path}`;
        const icon = f.is_apk ? '📦' : '📄';
        return `<div class="tree-file">`
          + `<div class="tree-file-left">`
          + `<span>${icon}</span>`
          + `<a class="tree-file-name mono" href="${escHtml(f.path)}" download title="${escHtml(f.path)}">${highlight(f.name, q)}</a>`
          + `</div>`
          + `<div class="tree-file-right">`
          + `<span class="muted mono">${escHtml(f.size_human)}</span>`
          + `<a class="btn btn-sm btn-dl" href="${escHtml(f.path)}" download>下载</a>`
          + `<button class="btn btn-sm" type="button" data-copy-url="${escHtml(absUrl)}">复制直链</button>`
          + `</div>`
          + `</div>`;
      }).join('');

      const browseLink = (node.files && node.files.length)
        ? ` <a class="muted" style="font-weight:400;font-size:.8rem" href="${escHtml(node.path)}/index.html" onclick="event.stopPropagation()">[目录页]</a>`
        : '';

      return `<details class="tree-dir"${openAttr}>`
        + `<summary><span>📁 <code>${escHtml(node.label || node.name)}/</code></span>`
        + `<span class="muted" style="font-weight:400;font-size:.82rem">(${node._count} 项 · ${escHtml(fmtBytes(node._bytes))})</span>${browseLink}</summary>`
        + `<div class="tree-children">${dirsHtml}${filesHtml}</div>`
        + `</details>`;
    }

    let TREE_DEVICE = 'all';

    function currentTreeRoot() {
      const devices = PACKAGE_TREE_DATA?.devices || {};
      if (TREE_DEVICE !== 'all' && devices[TREE_DEVICE]) {
        return devices[TREE_DEVICE];
      }
      return {
        name: '/',
        path: '',
        file_count: PACKAGE_TREE_DATA?.file_count || 0,
        total_bytes: PACKAGE_TREE_DATA?.total_bytes || 0,
        total_human: PACKAGE_TREE_DATA?.total_human || '-',
        dirs: Object.entries(devices).map(([slug, node]) => ({
          ...node,
          label: node.label || `${REPO_DATA.device_names[slug] || slug} · ${slug}`,
        })),
        files: [],
      };
    }

    function selectTreeDevice(device) {
      TREE_DEVICE = device;
      document.querySelectorAll('[data-tree-device]').forEach(b => {
        b.classList.toggle('active', b.dataset.treeDevice === device);
      });
      if (device !== 'all' && !PACKAGE_TREE_DATA?.devices?.[device]) return;
      renderPackageTree();
    }

    document.querySelectorAll('[data-tree-device]').forEach(btn => {
      btn.addEventListener('click', () => selectTreeDevice(btn.dataset.treeDevice));
    });

    function renderPackageTree() {
      const root = currentTreeRoot();
      if (!root || !root.dirs?.length) return;
      const box = document.getElementById('pkg-tree');
      const q = document.getElementById('pkg-search').value.trim().toLowerCase();
      const apkOnly = document.getElementById('chk-apk-only').checked;
      const showSystem = document.getElementById('chk-show-system').checked;
      // 当前筛选条件下被隐藏的 base 文件数；搜索时单独统计其中的匹配数用于提示
      const hiddenBase = showSystem ? 0 : countSystemFiles(root, apkOnly, '');
      const hiddenBaseMatches = (q && !showSystem) ? countSystemFiles(root, apkOnly, q) : 0;

      const filtered = filterNode(root, q, apkOnly, showSystem);
      if (!filtered || !filtered.dirs.length) {
        document.getElementById('tree-stats').textContent = '0 项匹配';
        let hint = '没有找到匹配的软件包。';
        if (hiddenBaseMatches > 0) {
          hint = `没有找到匹配的软件包；基础系统包中有 ${hiddenBaseMatches} 个匹配已隐藏，勾选「显示基础系统包」后可查看。`;
        } else if (!q && hiddenBase > 0) {
          hint = `当前机型仅有已隐藏的基础系统包（${hiddenBase} 个），勾选「显示基础系统包」后可查看。`;
        }
        box.innerHTML = `<div class="tree-empty">${escHtml(hint)}</div>`;
        return;
      }

      const deviceHint = TREE_DEVICE === 'all'
        ? ` · ${root.dirs.length} 款机型`
        : ` · ${root.label || TREE_DEVICE}`;
      if (q) {
        const extra = hiddenBaseMatches > 0 ? `，基础系统包中另有 ${hiddenBaseMatches} 个匹配已隐藏` : '';
        document.getElementById('tree-stats').textContent =
          `命中 ${filtered._count} 个文件 · ${fmtBytes(filtered._bytes)}（当前视图共 ${root.file_count} 个${extra}）`;
      } else {
        const extra = hiddenBase > 0 ? `（已隐藏基础系统包 ${hiddenBase} 个）` : '';
        document.getElementById('tree-stats').textContent =
          `共 ${filtered._count} 个文件 · ${fmtBytes(filtered._bytes)}${deviceHint}${extra}`;
      }

      const defaultOpen = Boolean(q) || TREE_DEVICE !== 'all';
      box.innerHTML = filtered.dirs.map(d => renderDirHtml(d, q, defaultOpen, showSystem)).join('');
      box.querySelectorAll('[data-copy-url]').forEach(btn => {
        btn.addEventListener('click', () => copyText(btn.getAttribute('data-copy-url'), '已复制单包下载直链'));
      });
    }

    let searchTimer = null;
    document.getElementById('pkg-search').addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(renderPackageTree, 80);
    });
    document.getElementById('chk-apk-only').addEventListener('change', renderPackageTree);
    document.getElementById('chk-show-system').addEventListener('change', renderPackageTree);
    document.getElementById('btn-expand-all').addEventListener('click', () => {
      document.querySelectorAll('#pkg-tree details.tree-dir').forEach(d => d.open = true);
    });
    document.getElementById('btn-collapse-all').addEventListener('click', () => {
      document.querySelectorAll('#pkg-tree details.tree-dir').forEach(d => d.open = false);
    });
    document.addEventListener('keydown', e => {
      if (e.key === '/' && document.activeElement.tagName !== 'INPUT') {
        e.preventDefault();
        document.getElementById('pkg-search').focus();
      }
    });

    fetch('packages-tree.json')
      .then(r => r.json())
      .then(data => {
        PACKAGE_TREE_DATA = data;
        renderPackageTree();
      })
      .catch(() => {
        document.getElementById('pkg-tree').innerHTML = '<div class="tree-empty">无法加载 packages-tree.json</div>';
      });
  </script>
</body>
</html>
"""


def render_index_html(
    meta: dict[str, Any],
    feeds_by_device: dict[str, list[dict[str, Any]]],
    device_order: list[str],
    base_url: str,
) -> str:
    esc = html.escape
    device_names = meta.get("device_names") or {}
    first_device = device_order[0] if device_order else ""
    first_feeds = feeds_by_device.get(first_device, [])
    total_apks = sum(f["apk_count"] for feeds in feeds_by_device.values() for f in feeds)
    feed_rows = []
    for f in first_feeds:
        feed_rows.append(
            f'<tr>'
            f'<td><a href="{esc(f["browse_path"])}"><code>{esc(f["dir"])}/</code></a></td>'
            f'<td><a href="{esc(f["index_path"])}" download><code>packages.adb</code></a></td>'
            f'<td>{f["apk_count"]}</td>'
            f'<td class="mono">{esc(f["total_human"])}</td>'
            f'</tr>'
        )
    device_tabs = [
        f'<button class="btn{" active" if i == 0 else ""}" type="button" '
        f'data-repo-device="{esc(dev)}" title="{esc(dev)}">{esc(device_names.get(dev, dev))}</button>'
        for i, dev in enumerate(device_order)
    ]
    tree_device_tabs = [
        '<button class="btn active" type="button" data-tree-device="all">全部机型</button>',
        *[
            f'<button class="btn" type="button" data-tree-device="{esc(dev)}" '
            f'title="{esc(dev)}">{esc(device_names.get(dev, dev))}</button>'
            for dev in device_order
        ],
    ]
    repo_data = {
        "devices": device_order,
        "device_order": device_order,
        "device_names": device_names,
        "feeds": feeds_by_device,
    }
    if meta["untested_device_count"] == 0:
        notice_device_text = f'其中 <strong>{meta["tested_device_count"]}</strong> 款均已有实机验证记录'
    else:
        notice_device_text = (
            f'其中 <strong>{meta["tested_device_count"]}</strong> 款已有实机验证记录，'
            f'其余 <strong>{meta["untested_device_count"]}</strong> 款尚未实机验证'
        )

    raw_sha = meta.get("zwrt_sha") or ""
    remote_sha = meta.get("remote_zwrt_sha") or ""
    builder_sha = meta.get("builder_sha") or ""
    builder_repo = meta["builder_repo"]
    repo_list_rel = f"repos/{first_device}/zwrt-builder.list" if first_device else "zwrt-builder.list"
    replace = {
        "__UPSTREAM_REPO__": esc(meta["upstream_repo"]),
        "__UPSTREAM_BRANCH__": esc(meta["upstream_branch"]),
        "__KERNEL_VER__": esc(meta["kernel_version"]),
        "__BUILDER_REPO__": esc(builder_repo),
        "__BUILDER_SHA__": esc(builder_sha),
        "__BUILDER_SHORT__": esc(builder_sha[:8] if builder_sha else "local"),
        "__BUILDER_SHA_OR_NA__": esc(builder_sha or "N/A"),
        "__BUILDER_REF__": esc(meta.get("builder_ref") or "main"),
        "__RUN_URL__": esc(meta.get("run_url") or f"https://github.com/{builder_repo}/actions"),
        "__RUN_ID__": esc(str(meta.get("run_id") or "-")),
        "__DEVICE_SOURCE__": esc(meta.get("device_source") or "all"),
        "__ZWRT_SHA__": esc(raw_sha),
        "__ZWRT_SHORT__": esc(raw_sha[:8] if raw_sha else "unknown"),
        "__REMOTE_SHA_OR_ZWRT__": esc(remote_sha or raw_sha),
        "__REMOTE_SHA_OR_NONE__": esc(remote_sha or "未采集"),
        "__REMOTE_SHORT__": esc(remote_sha[:8] if remote_sha else "N/A"),
        "__BUILT_AT__": esc(meta["built_at"]),
        "__BUILT_AT_DISPLAY__": esc(meta["built_at_display"]),
        "__DEVICE_COUNT__": str(meta["device_count"]),
        "__TESTED_COUNT__": str(meta["tested_device_count"]),
        "__UNTESTED_COUNT__": str(meta["untested_device_count"]),
        "__NOTICE_DEVICE_TEXT__": notice_device_text,
        "__TOTAL_APKS__": str(total_apks),
        "__FEED_ROWS__": "".join(feed_rows),
        "__DEVICE_TABS__": "".join(device_tabs),
        "__TREE_DEVICE_TABS__": "".join(tree_device_tabs),
        "__REPO_LIST__": esc(repo_list_rel),
        "__BASE_URL__": esc(base_url),
        "__BASE_URL_JSON__": json.dumps(base_url),
        "__REPO_DATA_JSON__": json.dumps(repo_data, ensure_ascii=False).replace("</", "<\\/"),
        "__SITE_META_JSON__": json.dumps(meta, ensure_ascii=False).replace("</", "<\\/"),
    }
    page = HTML_TEMPLATE
    for k, v in replace.items():
        page = page.replace(k, v)
    return page


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", required=True)
    ap.add_argument("--devices", required=True, help="configs/devices.json")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--builder-repo", required=True)
    ap.add_argument("--upstream-repo", default="fxfall/ZWRT")
    ap.add_argument("--upstream-branch", default="master")
    ap.add_argument("--profile", default="merged", help="APK 来源机型说明（形如 star_sg350h+zte_g7615）")
    ap.add_argument("--zwrt-sha", required=True)
    ap.add_argument("--kernel-ver", required=True)
    ap.add_argument("--builder-sha", default="")
    ap.add_argument("--builder-ref", default="main")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--run-url", default="")
    ap.add_argument("--releases-json", default="", help="本地 releases JSON（离线测试）")
    ap.add_argument("--skip-remote-api", action="store_true")
    args = ap.parse_args()

    site_dir = Path(args.site_dir)
    base_url = args.base_url.rstrip("/")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""

    reg = json.loads(Path(args.devices).read_text(encoding="utf-8"))
    devices = reg["devices"]

    releases: list[dict[str, Any]] = []
    if args.releases_json and Path(args.releases_json).is_file():
        releases = json.loads(Path(args.releases_json).read_text(encoding="utf-8"))
    elif not args.skip_remote_api:
        # 分页拉取全部 Release（每页 100，最多 5 页），保证多机型历史发布不被截断
        for page in range(1, 6):
            data = github_get_json(
                f"https://api.github.com/repos/{args.builder_repo}/releases?per_page=100&page={page}", token
            )
            if not isinstance(data, list) or not data:
                break
            releases.extend(data)
            if len(data) < 100:
                break

    inventory_all, recent_releases = collect_releases(devices, releases)

    # 门户仅展示「本次实际参与编译的机型」，按 --profile 的 device_source 过滤；
    # 无法解析时回退到已有 Release 的机型，仍为空则兜底展示全部登记机型。
    compiled_slugs = resolve_compiled_slugs(args.profile, devices, inventory_all)
    if compiled_slugs:
        allowed = set(compiled_slugs)
        inventory = [r for r in inventory_all if r["slug"] in allowed]
    else:
        inventory = inventory_all
        print("[WARN] 未能从 --profile 解析出已编译机型，回退展示全部登记机型", file=sys.stderr)
    upstream_branch = args.upstream_branch.strip() or "master"
    remote_sha = ""
    remote_msg = ""
    remote_date = ""
    if not args.skip_remote_api:
        branch_q = urllib.parse.quote(upstream_branch, safe="")
        cdata = github_get_json(f"https://api.github.com/repos/{args.upstream_repo}/commits/{branch_q}", token)
        if isinstance(cdata, dict):
            remote_sha = cdata.get("sha") or ""
            remote_msg = (cdata.get("commit") or {}).get("message") or ""
            remote_date = ((cdata.get("commit") or {}).get("committer") or {}).get("date") or ""

    tree, feeds_by_device, repo_devices = build_package_tree(site_dir)
    if not feeds_by_device:
        print(f"ERROR: {site_dir}/repos/<机型>/ 下未找到任何 packages.adb 索引", file=sys.stderr)
        return 1

    for node in tree["devices"].values():
        write_directory_indexes(site_dir, node)

    device_names = {d["slug"]: d["name"] for d in devices}
    for dev, node in tree["devices"].items():
        node["label"] = f"{device_names.get(dev, dev)} · {dev}"

    all_lines = ["# ZWRT-Build 在线 APK 软件源（按机型独立，汇总清单）"]
    for device in repo_devices:
        dev_lines = [f"{base_url}/{f['index_path']}" for f in feeds_by_device[device]]
        (site_dir / "repos" / device / "zwrt-builder.list").write_text(
            "\n".join(dev_lines) + "\n",
            encoding="utf-8",
        )
        all_lines.extend(["", f"# {device}", *dev_lines])
    (site_dir / "zwrt-builder.list").write_text("\n".join(all_lines) + "\n", encoding="utf-8")

    now = dt.datetime.now(dt.timezone.utc)
    meta = {
        "repo_mode": "per-device",
        "repo_devices": repo_devices,
        "device_names": device_names,
        "builder_repo": args.builder_repo,
        "upstream_repo": args.upstream_repo,
        "upstream_branch": upstream_branch,
        "device_source": args.profile,
        "zwrt_sha": args.zwrt_sha,
        "remote_zwrt_sha": remote_sha,
        "remote_zwrt_msg": remote_msg.splitlines()[0] if remote_msg else "",
        "remote_zwrt_date": remote_date,
        "builder_sha": args.builder_sha,
        "builder_ref": args.builder_ref,
        "run_id": args.run_id,
        "run_url": args.run_url,
        "kernel_version": args.kernel_ver,
        "device_count": len(inventory),
        "tested_device_count": sum(1 for r in inventory if r.get("tested")),
        "untested_device_count": sum(1 for r in inventory if not r.get("tested")),
        "mt76_device_count": sum(1 for r in inventory if r.get("wifi_variant") == "mt76"),
        "ath12k_device_count": sum(1 for r in inventory if r.get("wifi_variant") == "ath12k"),
        "built_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "built_at_display": now.strftime("%Y-%m-%d %H:%M UTC"),
    }

    (site_dir / "releases.json").write_text(
        json.dumps({"meta": meta, "inventory": inventory, "recent_releases": recent_releases}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (site_dir / "packages-tree.json").write_text(
        json.dumps(tree, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (site_dir / "index.html").write_text(render_index_html(meta, feeds_by_device, repo_devices, base_url), encoding="utf-8")

    feed_count = sum(len(fs) for fs in feeds_by_device.values())
    total_apks = sum(f["apk_count"] for fs in feeds_by_device.values() for f in fs)
    published = sum(1 for r in inventory if r["latest"])
    print(f"=== Pages 门户已生成：{site_dir} ===")
    print(f"机型软件源: {len(repo_devices)} 个，feed: {feed_count} 个，apk: {total_apks} 个，目录树总大小: {tree['total_human']}")
    print(f"门户展示机型: {len(inventory)} 款（configs 登记 {len(devices)} 款），其中已匹配 Release: {published}/{len(inventory)}")
    print(f"编译上游: {args.zwrt_sha[:8]} | 远程 {upstream_branch}: {remote_sha[:8] if remote_sha else 'N/A'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
