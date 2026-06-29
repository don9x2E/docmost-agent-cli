#!/usr/bin/env python3
"""Safely append Docmost page links by mutating ProseMirror JSON content.

Existing Docmost rich pages must not be updated through a Markdown round-trip
when link/mark preservation matters. This helper fetches JSON content, appends
new link list items under named headings, updates with format=json, and verifies
that pre-existing link refs are still present.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docmost_auth import Client, load_session, redact

LIST_TYPES = {"orderedList", "bulletList"}


class DocmostJsonLinkError(RuntimeError):
    pass


def extract_data(response: dict[str, Any]) -> dict[str, Any]:
    data = response.get("data", response)
    return data if isinstance(data, dict) else response


def load_page_json(client: Client, page_id: str) -> dict[str, Any]:
    info = extract_data(client.post_json("/pages/info", {"pageId": page_id, "includeContent": True, "format": "json"}))
    content = info.get("content")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError as exc:
            raise DocmostJsonLinkError("Page content is not JSON; refusing Markdown round-trip") from exc
    if not isinstance(content, dict) or content.get("type") != "doc" or not isinstance(content.get("content"), list):
        raise DocmostJsonLinkError("Page content is not a ProseMirror JSON document")
    info["content"] = content
    return info


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip().casefold()


def node_text(node: Any) -> str:
    if isinstance(node, list):
        return "".join(node_text(child) for child in node)
    if not isinstance(node, dict):
        return ""
    text = str(node.get("text", "")) if node.get("type") == "text" else ""
    content = node.get("content")
    if isinstance(content, list):
        text += "".join(node_text(child) for child in content)
    return text


def collect_link_refs(node: Any) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    if isinstance(node, list):
        for child in node:
            refs.extend(collect_link_refs(child))
        return refs
    if not isinstance(node, dict):
        return refs

    if node.get("type") == "text":
        text = str(node.get("text", ""))
        for mark in node.get("marks") or []:
            if isinstance(mark, dict) and mark.get("type") == "link":
                href = (mark.get("attrs") or {}).get("href")
                if href:
                    refs.append((text, str(href)))
    content = node.get("content")
    if isinstance(content, list):
        refs.extend(collect_link_refs(content))
    return refs


def make_link_item(title: str, url: str) -> dict[str, Any]:
    return {
        "type": "listItem",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": title,
                        "marks": [
                            {
                                "type": "link",
                                "attrs": {
                                    "href": url,
                                    "target": "_blank",
                                    "rel": "noopener noreferrer nofollow",
                                    "class": None,
                                    "title": None,
                                },
                            }
                        ],
                    }
                ],
            }
        ],
    }


def coerce_sections(raw: dict[str, Any], page_id_override: str | None) -> tuple[str, list[dict[str, Any]]]:
    page_id = page_id_override or raw.get("pageId") or raw.get("page_id")
    if not page_id:
        raise DocmostJsonLinkError("pageId is required in JSON file or --page-id")

    raw_sections = raw.get("sections") or raw.get("sectionLinks") or raw.get("section_links")
    if not raw_sections:
        raise DocmostJsonLinkError("links JSON must contain sections")

    if isinstance(raw_sections, dict):
        iterable = [{"sectionTitle": key, "links": value} for key, value in raw_sections.items()]
    elif isinstance(raw_sections, list):
        iterable = raw_sections
    else:
        raise DocmostJsonLinkError("sections must be an object or array")

    sections: list[dict[str, Any]] = []
    for entry in iterable:
        if not isinstance(entry, dict):
            raise DocmostJsonLinkError("each section entry must be an object")
        section_title = entry.get("sectionTitle") or entry.get("section") or entry.get("title")
        links = entry.get("links")
        if not section_title or not isinstance(links, list):
            raise DocmostJsonLinkError("each section requires sectionTitle and links[]")
        clean_links = []
        for link in links:
            if not isinstance(link, dict):
                raise DocmostJsonLinkError("each link must be an object")
            title = str(link.get("title") or "").strip()
            url = str(link.get("url") or link.get("href") or "").strip()
            if not title or not url:
                raise DocmostJsonLinkError("each link requires title and url")
            clean_links.append({"title": title, "url": url})
        sections.append({"sectionTitle": str(section_title).strip(), "links": clean_links})
    return str(page_id), sections


def find_section_list(doc: dict[str, Any], section_title: str) -> dict[str, Any]:
    content = doc.get("content")
    if not isinstance(content, list):
        raise DocmostJsonLinkError("document content is missing")
    wanted = normalize_text(section_title)

    for index, node in enumerate(content):
        if not isinstance(node, dict) or node.get("type") != "heading":
            continue
        if normalize_text(node_text(node)) != wanted:
            continue

        try:
            level = int((node.get("attrs") or {}).get("level") or 999)
        except (TypeError, ValueError):
            level = 999

        end = len(content)
        for cursor in range(index + 1, len(content)):
            other = content[cursor]
            if isinstance(other, dict) and other.get("type") == "heading":
                try:
                    other_level = int((other.get("attrs") or {}).get("level") or 999)
                except (TypeError, ValueError):
                    other_level = 999
                if other_level <= level:
                    end = cursor
                    break

        for cursor in range(index + 1, end):
            candidate = content[cursor]
            if isinstance(candidate, dict) and candidate.get("type") in LIST_TYPES:
                candidate.setdefault("content", [])
                if not isinstance(candidate["content"], list):
                    raise DocmostJsonLinkError(f"section list has invalid content: {section_title}")
                return candidate

        new_list = {"type": "orderedList", "attrs": {"start": 1}, "content": []}
        content.insert(index + 1, new_list)
        return new_list

    raise DocmostJsonLinkError(f"Section heading not found: {section_title}")


def apply_links(doc: dict[str, Any], sections: list[dict[str, Any]], allow_duplicate: bool) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for section in sections:
        section_title = section["sectionTitle"]
        list_node = find_section_list(doc, section_title)
        existing_refs = set(collect_link_refs(list_node))
        existing_titles = {normalize_text(text) for text, _href in existing_refs}
        existing_urls = {href for _text, href in existing_refs}
        section_changes = []

        for link in section["links"]:
            title = link["title"]
            url = link["url"]
            duplicate = (normalize_text(title) in existing_titles) or (url in existing_urls)
            if duplicate and not allow_duplicate:
                section_changes.append({"title": title, "url": url, "status": "skipped-duplicate"})
                continue
            list_node.setdefault("content", []).append(make_link_item(title, url))
            existing_titles.add(normalize_text(title))
            existing_urls.add(url)
            section_changes.append({"title": title, "url": url, "status": "appended"})

        changes.append({"sectionTitle": section_title, "links": section_changes})
    return changes


def ensure_link_counter_preserved(before: list[tuple[str, str]], after: list[tuple[str, str]]) -> None:
    before_counter = Counter(before)
    after_counter = Counter(after)
    missing = [ref for ref, count in before_counter.items() if after_counter[ref] < count]
    if missing:
        raise DocmostJsonLinkError(f"Existing link refs were not preserved: {missing[:5]}")


def backup_page(repo_root: Path, page_id: str, info: dict[str, Any]) -> str:
    backup_dir = repo_root / ".poc" / "search-results"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"docmost-page-{page_id}-json-before-link-update-{stamp}.json"
    backup_path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(backup_path)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Append Docmost page links while preserving ProseMirror JSON marks")
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--page-id")
    parser.add_argument("--links-json", required=True)
    parser.add_argument("--out-file")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-duplicate", action="store_true")
    args = parser.parse_args(argv)

    token: str | None = None
    try:
        started = time.perf_counter()
        repo_root = Path(args.repo_root).resolve()
        spec_path = Path(args.links_json).resolve()
        if not spec_path.exists():
            raise DocmostJsonLinkError(f"links JSON not found: {spec_path}")

        raw_spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
        page_id, sections = coerce_sections(raw_spec, args.page_id)
        session = load_session(repo_root, error_cls=DocmostJsonLinkError)
        token = str(session["token"])
        client = Client(str(session["url"]), token, repo_root=repo_root, error_cls=DocmostJsonLinkError)

        before_info = load_page_json(client, page_id)
        before_doc = before_info["content"]
        before_links = collect_link_refs(before_doc)

        mutated_doc = copy.deepcopy(before_doc)
        section_results = apply_links(mutated_doc, sections, args.allow_duplicate)
        appended_count = sum(1 for section in section_results for link in section["links"] if link["status"] == "appended")
        skipped_count = sum(1 for section in section_results for link in section["links"] if link["status"].startswith("skipped"))

        after_links_local = collect_link_refs(mutated_doc)
        ensure_link_counter_preserved(before_links, after_links_local)

        backup_file = None
        status = "dry-run" if args.dry_run else "unchanged"
        verified_after_update = False
        after_link_count = len(after_links_local)

        if not args.dry_run and appended_count > 0:
            backup_file = backup_page(repo_root, page_id, before_info)
            update_payload: dict[str, Any] = {
                "pageId": page_id,
                "content": mutated_doc,
                "format": "json",
                "operation": "replace",
            }
            if before_info.get("title"):
                update_payload["title"] = before_info.get("title")
            client.post_json("/pages/update", update_payload, timeout=60)

            refreshed_info = load_page_json(client, page_id)
            refreshed_links = collect_link_refs(refreshed_info["content"])
            ensure_link_counter_preserved(before_links, refreshed_links)
            for section in section_results:
                for link in section["links"]:
                    if link["status"] == "appended" and (link["title"], link["url"]) not in refreshed_links:
                        raise DocmostJsonLinkError(f"Appended link not visible after update: {link['title']}")
            status = "updated"
            verified_after_update = True
            after_link_count = len(refreshed_links)

        receipt: dict[str, Any] = {
            "status": status,
            "pageId": page_id,
            "title": before_info.get("title"),
            "dryRun": bool(args.dry_run),
            "oldLinkCount": len(before_links),
            "afterLinkCount": after_link_count,
            "appendedCount": appended_count,
            "skippedDuplicateCount": skipped_count,
            "sections": section_results,
            "backupFile": backup_file,
            "preservedExistingLinks": True,
            "verifiedAfterUpdate": verified_after_update,
            "requestCount": client.request_count,
            "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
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
