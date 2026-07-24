#!/usr/bin/env python3
"""Upload a Markdown file to Docmost using the cached Community session token.

This helper avoids printing tokens/passwords and relies on the shared auth
module for one-shot read-only re-login when the cached session is stale.
It is used by Upload-DocmostMarkdown.ps1.

Optional --upload-local-images rewrites local Markdown/Obsidian image refs to
Docmost /api/files/... attachments after the page exists.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from docmost_auth import Client, load_session, redact

POSITION_FIRST = "aaaaa"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}

# ![alt](path) and ![alt](<path with spaces>)
MD_IMAGE_RE = re.compile(
    r"!\[(?P<alt>[^\]]*)\]\(\s*(?:<(?P<angle>[^>]+)>|(?P<path>[^)\s]+))\s*(?:\"[^\"]*\")?\s*\)"
)
# ![[image.png]], ![[folder/image.png|300]], ![[image.png|caption]]
WIKI_IMAGE_RE = re.compile(r"!\[\[(?P<target>[^\]|#]+)(?:#[^\]|]*)?(?:\|(?P<option>[^\]]*))?\]\]")


class DocmostUploadError(RuntimeError):
    pass


@dataclass(frozen=True)
class LocalImageRef:
    kind: str  # markdown | obsidian
    raw: str
    alt: str
    start: int
    end: int


def extract_items(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data", response)
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"]
    if isinstance(data, list):
        return data
    if isinstance(response.get("items"), list):
        return response["items"]
    return []


def extract_data(response: dict[str, Any]) -> dict[str, Any]:
    data = response.get("data", response)
    return data if isinstance(data, dict) else response


def extract_id(response: dict[str, Any]) -> str | None:
    if response.get("id"):
        return str(response["id"])
    data = response.get("data")
    if isinstance(data, dict):
        for key in ("id", "pageId"):
            if data.get(key):
                return str(data[key])
        page = data.get("page")
        if isinstance(page, dict) and page.get("id"):
            return str(page["id"])
    return None


def resolve_space(client: Client, *, space_id: str | None, space_slug: str | None, space_name: str | None) -> dict[str, Any]:
    if space_id:
        return {"id": space_id, "slug": space_slug or "", "name": space_name or ""}
    spaces = extract_items(client.post_json("/spaces", {"limit": 100}))
    if space_slug:
        matches = [s for s in spaces if str(s.get("slug", "")).casefold() == space_slug.casefold()]
    elif space_name:
        matches = [s for s in spaces if str(s.get("name", "")).casefold() == space_name.casefold()]
    else:
        raise DocmostUploadError("One of --space-id, --space-slug, or --space-name is required")
    if not matches:
        wanted = space_slug or space_name
        raise DocmostUploadError(f"Space not found: {wanted}")
    if len(matches) > 1:
        raise DocmostUploadError(f"Space is ambiguous: {space_slug or space_name}")
    return matches[0]


def flatten_pages(client: Client, space_id: str, pages: list[dict[str, Any]], seen: set[str] | None = None) -> list[dict[str, Any]]:
    seen = seen or set()
    result: list[dict[str, Any]] = []
    for page in pages:
        page_id = str(page.get("id") or "")
        if page_id in seen:
            continue
        if page_id:
            seen.add(page_id)
        result.append(page)
        children = page.get("children") or []
        if children:
            result.extend(flatten_pages(client, space_id, list(children), seen))
        elif page_id and page.get("hasChildren"):
            child_response = client.post_json("/pages/sidebar-pages", {"spaceId": space_id, "pageId": page_id})
            result.extend(flatten_pages(client, space_id, extract_items(child_response), seen))
    return result


def resolve_parent(
    client: Client,
    *,
    space_id: str,
    parent_id: str | None,
    parent_title: str | None,
    parent_path: str | None,
) -> dict[str, Any] | None:
    if parent_id:
        info = extract_data(client.post_json("/pages/info", {"pageId": parent_id}))
        return info
    if not parent_title and not parent_path:
        return None

    roots = extract_items(client.post_json("/pages/sidebar-pages", {"spaceId": space_id}))

    # Fast path for common root-folder targets such as "06.가자공".
    # The earlier implementation flattened the full sidebar tree before matching,
    # which caused hundreds of API requests on spaces with many nested pages.
    if parent_title and not parent_path:
        wanted = parent_title.casefold()
        root_matches = [p for p in roots if str(p.get("title", "")).casefold() == wanted]
        if len(root_matches) == 1:
            return root_matches[0]
        if len(root_matches) > 1:
            raise DocmostUploadError(f"Parent page is ambiguous at root: {parent_title}; use --parent-id")

        queue = [p for p in roots if p.get("hasChildren") and p.get("id")]
        seen: set[str] = set()
        while queue:
            current = queue.pop(0)
            current_id = str(current.get("id"))
            if current_id in seen:
                continue
            seen.add(current_id)
            child_response = client.post_json("/pages/sidebar-pages", {"spaceId": space_id, "pageId": current_id})
            children = extract_items(child_response)
            matches = [p for p in children if str(p.get("title", "")).casefold() == wanted]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise DocmostUploadError(f"Parent page is ambiguous: {parent_title}; use --parent-id")
            queue.extend([p for p in children if p.get("hasChildren") and p.get("id")])
        raise DocmostUploadError(f"Parent page not found: {parent_title}")

    wanted = parent_path or parent_title or ""
    pages = flatten_pages(client, space_id, roots)
    if parent_path:
        parts = [p.strip() for p in parent_path.split("/") if p.strip()]
        # Build paths from parentPageId relationships.
        by_id = {str(p.get("id")): p for p in pages if p.get("id")}

        def build_path(page: dict[str, Any]) -> str:
            names = [str(page.get("title", ""))]
            parent = page.get("parentPageId")
            while parent and str(parent) in by_id:
                page = by_id[str(parent)]
                names.append(str(page.get("title", "")))
                parent = page.get("parentPageId")
            return " / ".join(reversed(names))

        matches = [p for p in pages if build_path(p).casefold() == " / ".join(parts).casefold()]
    else:
        matches = [p for p in pages if str(p.get("title", "")).casefold() == wanted.casefold()]

    if not matches:
        raise DocmostUploadError(f"Parent page not found: {wanted}")
    if len(matches) > 1:
        raise DocmostUploadError(f"Parent page is ambiguous: {wanted}; use --parent-id")
    return matches[0]


def child_pages(client: Client, *, space_id: str, parent_id: str | None) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {"spaceId": space_id}
    if parent_id:
        payload["pageId"] = parent_id
    return extract_items(client.post_json("/pages/sidebar-pages", payload))


def verify_content(info: dict[str, Any], snippets: list[str]) -> dict[str, bool]:
    if not snippets:
        return {}
    serialized = json.dumps(info.get("content", info), ensure_ascii=False)
    return {snippet: (snippet in serialized) for snippet in snippets}


def has_rich_refs(node: Any) -> bool:
    """Return True for content that Markdown replace can silently degrade."""
    if isinstance(node, str):
        try:
            node = json.loads(node)
        except ValueError:
            return False
    if isinstance(node, list):
        return any(has_rich_refs(child) for child in node)
    if not isinstance(node, dict):
        return False
    node_type = str(node.get("type") or "")
    if node_type in {"image", "file", "attachment"}:
        return True
    for mark in node.get("marks") or []:
        if isinstance(mark, dict) and mark.get("type") == "link":
            return True
    return has_rich_refs(node.get("content") or [])


def _looks_like_image_path(path: str) -> bool:
    suffix = Path(path.split("?", 1)[0]).suffix.lower()
    return suffix in IMAGE_EXTENSIONS


def is_remote_or_embedded_image_src(src: str) -> bool:
    value = (src or "").strip()
    if not value:
        return True
    lowered = value.casefold()
    if lowered.startswith(("http://", "https://", "data:", "mailto:")):
        return True
    if lowered.startswith("/api/files/"):
        return True
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https", "data"}:
        return True
    return False


def collect_local_image_refs(markdown: str) -> list[LocalImageRef]:
    refs: list[LocalImageRef] = []
    occupied: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied)

    for match in MD_IMAGE_RE.finditer(markdown):
        src = (match.group("angle") or match.group("path") or "").strip()
        src = unquote(src)
        if is_remote_or_embedded_image_src(src) or not _looks_like_image_path(src):
            continue
        refs.append(
            LocalImageRef(
                kind="markdown",
                raw=src,
                alt=match.group("alt") or Path(src).name,
                start=match.start(),
                end=match.end(),
            )
        )
        occupied.append((match.start(), match.end()))

    for match in WIKI_IMAGE_RE.finditer(markdown):
        if overlaps(match.start(), match.end()):
            continue
        target = (match.group("target") or "").strip()
        target = unquote(target)
        if not target or is_remote_or_embedded_image_src(target):
            continue
        if not _looks_like_image_path(target):
            # Obsidian embeds can omit extension for notes; only keep image-like targets.
            continue
        option = (match.group("option") or "").strip()
        alt = Path(target).name if not option or option.replace("x", "").replace(".", "").isdigit() else option
        refs.append(
            LocalImageRef(
                kind="obsidian",
                raw=target,
                alt=alt or Path(target).name,
                start=match.start(),
                end=match.end(),
            )
        )
        occupied.append((match.start(), match.end()))

    refs.sort(key=lambda item: item.start)
    return refs


def resolve_local_image_path(
    raw: str,
    markdown_path: Path,
    *,
    image_roots: list[Path] | None = None,
    max_ancestor_levels: int = 8,
) -> Path | None:
    raw = (raw or "").strip().replace("\\", "/")
    if not raw:
        return None

    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve() if candidate.is_file() else None

    base = markdown_path.parent
    direct = (base / raw).resolve()
    if direct.is_file():
        return direct

    search_dirs: list[Path] = []
    current = base
    for _ in range(max(0, max_ancestor_levels)):
        search_dirs.append(current)
        if current.parent == current:
            break
        current = current.parent
    for root in image_roots or []:
        resolved_root = root.resolve()
        if resolved_root not in search_dirs:
            search_dirs.append(resolved_root)

    name = Path(raw).name
    for folder in search_dirs:
        for relative in (raw, name):
            hit = (folder / relative).resolve()
            if hit.is_file():
                return hit
    return None


def plan_local_images(
    markdown: str,
    markdown_path: Path,
    *,
    image_roots: list[Path] | None = None,
) -> dict[str, Any]:
    refs = collect_local_image_refs(markdown)
    resolved: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    seen_paths: dict[str, str] = {}

    for ref in refs:
        path = resolve_local_image_path(ref.raw, markdown_path, image_roots=image_roots)
        item = {"kind": ref.kind, "raw": ref.raw, "alt": ref.alt}
        if path is None:
            missing.append(item)
            continue
        key = str(path)
        if key not in seen_paths:
            seen_paths[key] = key
            resolved.append({**item, "path": key, "bytes": path.stat().st_size})
        else:
            resolved.append({**item, "path": key, "bytes": path.stat().st_size, "deduped": True})

    return {
        "enabled": True,
        "refCount": len(refs),
        "resolved": resolved,
        "missing": missing,
        "uniqueFileCount": len(seen_paths),
    }


def rewrite_markdown_local_images(
    markdown: str,
    markdown_path: Path,
    url_by_path: dict[str, str],
    *,
    image_roots: list[Path] | None = None,
) -> str:
    refs = collect_local_image_refs(markdown)
    if not refs:
        return markdown

    pieces: list[str] = []
    cursor = 0
    for ref in refs:
        path = resolve_local_image_path(ref.raw, markdown_path, image_roots=image_roots)
        if path is None:
            continue
        url = url_by_path.get(str(path))
        if not url:
            continue
        pieces.append(markdown[cursor:ref.start])
        alt = ref.alt.replace("]", "")
        pieces.append(f"![{alt}]({url})")
        cursor = ref.end
    pieces.append(markdown[cursor:])
    return "".join(pieces)


def upload_local_images(
    client: Client,
    *,
    page_id: str,
    markdown: str,
    markdown_path: Path,
    image_roots: list[Path] | None = None,
) -> tuple[str, dict[str, Any]]:
    plan = plan_local_images(markdown, markdown_path, image_roots=image_roots)
    if plan["missing"]:
        missing = ", ".join(item["raw"] for item in plan["missing"][:8])
        more = "" if len(plan["missing"]) <= 8 else f" (+{len(plan['missing']) - 8} more)"
        raise DocmostUploadError(
            "Local image file(s) not found for --upload-local-images: "
            f"{missing}{more}. Use --image-root for vault/attachment folders."
        )

    url_by_path: dict[str, str] = {}
    uploaded: list[dict[str, Any]] = []
    for item in plan["resolved"]:
        path_str = str(item["path"])
        if path_str in url_by_path:
            continue
        path = Path(path_str)
        meta = client.post_file_upload(page_id=page_id, file_path=path)
        file_id = meta.get("id")
        file_name = meta.get("fileName") or path.name
        if not file_id:
            raise DocmostUploadError(f"File upload did not return id: {path.name}")
        url = f"/api/files/{file_id}/{file_name}"
        url_by_path[path_str] = url
        uploaded.append(
            {
                "path": path_str,
                "fileId": str(file_id),
                "fileName": str(file_name),
                "url": url,
                "bytes": item.get("bytes"),
            }
        )

    rewritten = rewrite_markdown_local_images(
        markdown,
        markdown_path,
        url_by_path,
        image_roots=image_roots,
    )
    return rewritten, {
        "enabled": True,
        "uploaded": uploaded,
        "refCount": plan["refCount"],
        "uniqueFileCount": plan["uniqueFileCount"],
        "missing": [],
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Upload Markdown to Docmost using cached session token")
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--markdown-path", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--space-id")
    parser.add_argument("--space-slug")
    parser.add_argument("--space-name")
    parser.add_argument("--parent-id")
    parser.add_argument("--parent-title")
    parser.add_argument("--parent-path")
    parser.add_argument("--verify-text", action="append", default=[])
    parser.add_argument("--out-file")
    parser.add_argument("--allow-duplicate", action="store_true")
    parser.add_argument("--replace-existing", action="store_true")
    parser.add_argument("--allow-rich-replace", action="store_true")
    parser.add_argument("--upload-local-images", action="store_true")
    parser.add_argument(
        "--image-root",
        action="append",
        default=[],
        help="Extra directory to search for local/Obsidian images (repeatable).",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    token: str | None = None
    try:
        repo_root = Path(args.repo_root).resolve()
        markdown_path = Path(args.markdown_path).resolve()
        if not markdown_path.exists():
            raise DocmostUploadError(f"Markdown file not found: {markdown_path}")
        if markdown_path.suffix.lower() not in {".md", ".markdown"}:
            raise DocmostUploadError(f"Markdown file expected, got: {markdown_path}")

        image_roots = [Path(p).resolve() for p in (args.image_root or [])]
        md_text = markdown_path.read_text(encoding="utf-8")
        local_image_plan = (
            plan_local_images(md_text, markdown_path, image_roots=image_roots)
            if args.upload_local_images
            else None
        )

        session = load_session(repo_root, error_cls=DocmostUploadError)
        token = str(session["token"])
        client = Client(str(session["url"]), token, repo_root=repo_root, error_cls=DocmostUploadError)
        started = time.perf_counter()

        space = resolve_space(client, space_id=args.space_id, space_slug=args.space_slug, space_name=args.space_name)
        space_id = str(space["id"])
        parent = resolve_parent(client, space_id=space_id, parent_id=args.parent_id, parent_title=args.parent_title, parent_path=args.parent_path)
        parent_id = str(parent["id"]) if parent and parent.get("id") else None

        siblings = child_pages(client, space_id=space_id, parent_id=parent_id)
        duplicate = next((p for p in siblings if str(p.get("title", "")).casefold() == args.title.casefold()), None)

        source_bytes = markdown_path.stat().st_size
        if args.dry_run:
            receipt: dict[str, Any] = {
                "status": "dry-run",
                "title": args.title,
                "space": {"id": space_id, "slug": space.get("slug", ""), "name": space.get("name", "")},
                "parent": {"id": parent_id, "title": parent.get("title", "") if parent else ""},
                "source": str(markdown_path),
                "sourceBytes": source_bytes,
                "duplicateWouldBlock": bool(duplicate),
                "uploadLocalImages": bool(args.upload_local_images),
                "localImages": local_image_plan,
                "requestCount": client.request_count,
                "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
            }
        else:
            allow_rich_replace = bool(args.allow_rich_replace or args.upload_local_images)
            local_images_receipt: dict[str, Any] | None = None
            content_for_update = md_text

            if duplicate and args.replace_existing:
                page_id = str(duplicate.get("id"))
                existing_info = extract_data(client.post_json("/pages/info", {"pageId": page_id, "includeContent": True, "format": "json"}))
                if has_rich_refs(existing_info.get("content")) and not allow_rich_replace:
                    raise DocmostUploadError(
                        "Existing page contains links/images/attachments; refusing Markdown replace. "
                        "Use AddLinksJson for link-only edits or pass --allow-rich-replace after a manual backup review."
                    )
                if args.upload_local_images:
                    content_for_update, local_images_receipt = upload_local_images(
                        client,
                        page_id=page_id,
                        markdown=md_text,
                        markdown_path=markdown_path,
                        image_roots=image_roots,
                    )
                client.post_json("/pages/update", {
                    "pageId": page_id,
                    "title": args.title,
                    "content": content_for_update,
                    "format": "markdown",
                    "operation": "replace",
                })
                status = "updated"
            else:
                if duplicate and not args.allow_duplicate:
                    raise DocmostUploadError(f"Duplicate page exists under target parent: {args.title} ({duplicate.get('id')})")
                import_response = client.post_import(space_id=space_id, parent_page_id=parent_id, title=args.title, markdown_path=markdown_path)
                page_id = extract_id(import_response)
                if not page_id:
                    raise DocmostUploadError("Import succeeded but page ID was not returned")
                if args.upload_local_images:
                    content_for_update, local_images_receipt = upload_local_images(
                        client,
                        page_id=page_id,
                        markdown=md_text,
                        markdown_path=markdown_path,
                        image_roots=image_roots,
                    )
                    client.post_json("/pages/update", {
                        "pageId": page_id,
                        "title": args.title,
                        "content": content_for_update,
                        "format": "markdown",
                        "operation": "replace",
                    })
                else:
                    client.post_json("/pages/update", {"pageId": page_id, "title": args.title})
                if parent_id:
                    client.post_json("/pages/move", {"pageId": page_id, "parentPageId": parent_id, "spaceId": space_id, "position": POSITION_FIRST})
                status = "uploaded"
            info = extract_data(client.post_json("/pages/info", {"pageId": page_id}))
            refreshed_siblings = child_pages(client, space_id=space_id, parent_id=parent_id)
            found = any(p.get("id") == page_id and p.get("title") == args.title for p in refreshed_siblings)
            content_verification = verify_content(info, list(args.verify_text))
            receipt = {
                "status": status,
                "pageId": page_id,
                "slugId": info.get("slugId"),
                "title": info.get("title"),
                "space": {"id": space_id, "slug": space.get("slug", ""), "name": space.get("name", "")},
                "parent": {"id": parent_id, "title": parent.get("title", "") if parent else ""},
                "source": str(markdown_path),
                "sourceBytes": source_bytes,
                "infoParentPageId": info.get("parentPageId"),
                "infoSpaceId": info.get("spaceId"),
                "foundInParentChildren": found,
                "contentVerifiedVia": "/api/pages/info",
                "contentVerification": content_verification,
                "uploadLocalImages": bool(args.upload_local_images),
                "localImages": local_images_receipt,
                "requestCount": client.request_count,
                "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
                "createdOrUpdatedAt": {"createdAt": info.get("createdAt"), "updatedAt": info.get("updatedAt")},
            }

        if args.out_file:
            out_path = Path(args.out_file)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(redact(str(exc), token), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
