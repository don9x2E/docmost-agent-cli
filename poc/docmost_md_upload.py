#!/usr/bin/env python3
"""Upload a Markdown file to Docmost using the cached Community session token.

This helper avoids printing tokens/passwords and relies on the shared auth
module for one-shot read-only re-login when the cached session is stale.
It is used by Upload-DocmostMarkdown.ps1.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from docmost_auth import Client, load_session, redact

POSITION_FIRST = "aaaaa"


class DocmostUploadError(RuntimeError):
    pass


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
                "requestCount": client.request_count,
                "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
            }
        else:
            if duplicate and args.replace_existing:
                page_id = str(duplicate.get("id"))
                existing_info = extract_data(client.post_json("/pages/info", {"pageId": page_id, "includeContent": True, "format": "json"}))
                if has_rich_refs(existing_info.get("content")) and not args.allow_rich_replace:
                    raise DocmostUploadError(
                        "Existing page contains links/images/attachments; refusing Markdown replace. "
                        "Use AddLinksJson for link-only edits or pass --allow-rich-replace after a manual backup review."
                    )
                md_content = markdown_path.read_text(encoding="utf-8")
                client.post_json("/pages/update", {
                    "pageId": page_id,
                    "title": args.title,
                    "content": md_content,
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
