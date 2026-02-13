#!/usr/bin/env python3
"""
chatgpt-export-cleaner — Strip hidden garbage from ChatGPT conversation exports.

OpenAI's "Export data" feature gives you a conversations.json file. It looks
innocent enough, but lurking inside is a stunning amount of invisible junk:

  - Tool-call JSON blobs (search_query, cursor, click, path, args...)
  - Citation markers (citeturn0search5, turn2news45, turn1view0...)
  - Fullwidth bracket citations (【cite】【turn0search5】【】)
  - Unicode Private Use Area characters (U+E200–U+E202) that render as ? boxes
  - Entity annotations (entity["brand","Apple",1])
  - Hash-based source refs (citesearch_f620363b7738446e9...)
  - Navigation markers (navlistRecent Copilot developments...)
  - Markdown formatting bloat (**, ###) that wastes tokens for LLM ingestion

This script converts conversations.json into clean, readable markdown files
with all the hidden garbage stripped out. Each conversation becomes one file
with YAML frontmatter metadata.

No dependencies required (uses ijson for streaming if available, falls back
to stdlib json).

Usage:
    python chatgpt_export_cleaner.py conversations.json
    python chatgpt_export_cleaner.py conversations.json -o clean_output/
    python chatgpt_export_cleaner.py conversations.json --keep-markdown
    python chatgpt_export_cleaner.py conversations.json --keep-code

For the full list of what gets stripped, see --help or the README.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


# ============================================================
# What we strip and why
# ============================================================

# Keys that indicate a JSON blob is a tool invocation, not real content.
# ChatGPT exports embed tool calls as content_type='code' with JSON like:
#     {"search_query": [...], "response_length": "short"}
#     {"open": "https://...", "response_length": "long"}
#     {"cursor": {"loc": ...}, "click": ...}
#     {"path": "/Parallel/link_.../web_search_preview", "args": "..."}
# These are NOT actual code — they're internal tool plumbing.
TOOL_CALL_KEYS = {
    # Web search / browsing
    "search_query", "response_length", "open", "find",
    # Computer use / browser actions
    "cursor", "click", "actions", "screenshot",
    # Tool routing
    "path", "args", "ref_id",
    # Shopping / products
    "product_query", "image_query",
    # Misc tools
    "calculator", "cmd", "query",
    # Inline metadata in text parts
    "task_violates_safety_guidelines", "installed_software",
    "os_name", "os_type", "os_version",
}

# Citation patterns found in ChatGPT exports (there are MANY variants):
#
#   Inline:     "citeturn0search5"
#   Bare:       "turn0search5turn0search17"
#   Bracketed:  "【cite】【turn0search5】【】"
#   News:       "【navlist】...【turn2news45,turn2news54】"
#   Views:      "【cite】turn1view0【】【】"
#   Hash-based: "citesearch_f620363b7738446e980d09ee3434f5f0_gulfnews"
#   Entity:     entity["brand","Apple",1]
#   PUA chars:  U+E200, U+E201, U+E202 (render as ? boxes in most fonts)
#
# Pattern: turnN<word>N — search, news, view, and whatever they add next.

_CITATION_RE = re.compile(
    r"\s*(?:cite\s*)?"              # optional "cite" prefix
    r"(?:turn\d+[a-z]+\d+[,\s]*)+" # one or more turnN<word>N
    r"\s*",
)

_BRACKET_CITATION_RE = re.compile(
    r"\u3010[^\u3011]*\u3011"       # anything inside 【...】 fullwidth brackets
)

# Unicode Private Use Area (U+E000–U+F8FF) — OpenAI's internal markup.
# These render as question marks in boxes or blank squares in most fonts/terminals.
_PUA_RE = re.compile(r"[\uE000-\uF8FF]+")

_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)


# ============================================================
# Cleaning functions
# ============================================================

def _is_tool_call_json(text: str) -> bool:
    """Detect if a text blob is a tool-call JSON invocation (metadata bloat)."""
    text = text.strip()
    if not text.startswith("{"):
        return False
    try:
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            return False
        return bool(parsed.keys() & TOOL_CALL_KEYS)
    except (json.JSONDecodeError, ValueError):
        return False


def _strip_inline_json(text: str) -> str:
    """Remove any lines that are standalone JSON objects or arrays."""
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        stripped = line.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or \
           (stripped.startswith("[") and stripped.endswith("]")):
            try:
                json.loads(stripped)
                continue  # valid JSON line — drop it
            except (json.JSONDecodeError, ValueError):
                pass
        cleaned.append(line)
    return "\n".join(cleaned)


def _strip_citations(text: str) -> str:
    """
    Remove all ChatGPT citation markers — inline, bracketed, PUA, entity, and hash-based.

    This is the big one. ChatGPT embeds multiple layers of citation markup:
    - Private Use Area Unicode chars (the invisible scaffolding)
    - Fullwidth bracket 【...】 wrappers
    - turnNsearchN / turnNnewsN / turnNviewN references
    - Bare "cite" and "navlist" words left after bracket stripping
    - citesearch_<hex>_<source> hash references
    - entity["type","Name",N] annotation markup
    """
    text = _PUA_RE.sub("", text)
    text = _BRACKET_CITATION_RE.sub("", text)
    text = _CITATION_RE.sub("", text)
    # Kill orphaned "cite" and "navlist..." left after bracket stripping
    text = re.sub(r"\bcite\b\s*", "", text)
    text = re.sub(r"\bnavlist\b[^\n]*", "", text)
    # citesearch_<hex>_<source> — hash-based source citations
    text = re.sub(r"\bcitesearch_[a-f0-9]+_\w+", "", text)
    # entity["type","Name",N] — OpenAI entity annotation markup
    text = re.sub(r'entity\["[^"]*","[^"]*",\d+\]', "", text)
    return text


def _strip_markdown_bold(text: str) -> str:
    """Remove all asterisks — bold, emphasis, bullets. Not worth the tokens."""
    return text.replace("*", "")


def _strip_headings(text: str) -> str:
    """Remove markdown heading markers (### Foo -> Foo). Keeps the text."""
    return _HEADING_RE.sub("", text)


def clean_text(text: str, keep_markdown: bool = False) -> str:
    """
    Apply all cleaning passes to a text string.

    Args:
        text: Raw text from ChatGPT export
        keep_markdown: If True, preserve ** bold and ### headings
    """
    text = _strip_citations(text)
    if not keep_markdown:
        text = _strip_markdown_bold(text)
        text = _strip_headings(text)
    return text


# ============================================================
# ChatGPT Export Parser
# ============================================================

def extract_message_text(
    message: dict,
    keep_code: bool = False,
    keep_markdown: bool = False,
) -> str | None:
    """
    Extract text content from a ChatGPT message node.

    Handles content_type: text, multimodal_text, code.
    Filters out tool-call JSON metadata that would bloat the output.
    Returns None for empty/unsupported content.
    """
    content = message.get("content", {})
    content_type = content.get("content_type", "")

    if content_type == "text":
        parts = content.get("parts", [])
        text_parts = []
        for p in parts:
            if isinstance(p, str) and p.strip():
                if _is_tool_call_json(p.strip()):
                    continue
                cleaned = _strip_inline_json(p)
                if cleaned.strip():
                    text_parts.append(cleaned)
        text = clean_text("".join(text_parts), keep_markdown=keep_markdown)
        return text.strip() if text.strip() else None

    elif content_type == "multimodal_text":
        parts = content.get("parts", [])
        text_parts = []
        for p in parts:
            if isinstance(p, str) and p.strip():
                if not _is_tool_call_json(p.strip()):
                    text_parts.append(p)
            elif isinstance(p, dict) and p.get("content_type") == "image_asset_pointer":
                text_parts.append("[image]")
        text = clean_text(" ".join(text_parts), keep_markdown=keep_markdown)
        return text.strip() if text.strip() else None

    elif content_type == "code":
        if not keep_code:
            return None
        text = content.get("text", "")
        if not text.strip():
            return None
        if _is_tool_call_json(text):
            return None
        return f"[code]: {text.strip()}"

    return None


def extract_user_profile(message: dict) -> dict | None:
    """Extract user profile and custom instructions from user_editable_context."""
    content = message.get("content", {})
    if content.get("content_type") != "user_editable_context":
        return None

    profile = content.get("user_profile", "")
    instructions = content.get("user_instructions", "")

    if not profile and not instructions:
        return None

    return {"user_profile": profile, "user_instructions": instructions}


def linearize_conversation(mapping: dict, current_node: str | None = None) -> list[dict]:
    """
    Traverse the ChatGPT conversation tree along the active branch,
    returning messages in chronological order.

    Uses current_node (the active leaf) and walks UP via parent pointers
    to reconstruct the correct path. This handles regenerations and
    edits correctly — always following the branch the user last interacted with.
    """
    if current_node and current_node in mapping:
        path_ids = []
        node_id = current_node
        while node_id:
            path_ids.append(node_id)
            node = mapping.get(node_id)
            if not node:
                break
            node_id = node.get("parent")
        path_ids.reverse()
    else:
        root_id = None
        for nid, node in mapping.items():
            if node.get("parent") is None:
                root_id = nid
                break
        if not root_id:
            return []

        path_ids = []
        nid = root_id
        while nid:
            path_ids.append(nid)
            node = mapping.get(nid)
            if not node:
                break
            children = node.get("children", [])
            nid = children[-1] if children else None

    messages = []
    for node_id in path_ids:
        node = mapping.get(node_id)
        if not node:
            continue
        msg = node.get("message")
        if not msg:
            continue

        role = msg.get("author", {}).get("role", "unknown")

        profile = extract_user_profile(msg)
        if profile:
            messages.append({
                "role": "profile",
                "text": None,
                "profile": profile,
                "create_time": msg.get("create_time"),
            })
        else:
            text = extract_message_text(msg)
            if text and role in ("user", "assistant"):
                messages.append({
                    "role": role,
                    "text": text,
                    "create_time": msg.get("create_time"),
                })

    return messages


# ============================================================
# Output formatting
# ============================================================

def slugify(text: str, max_len: int = 80) -> str:
    """Convert text to a filesystem-safe slug."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text[:max_len] if text else "untitled"


def format_conversation_markdown(messages: list[dict]) -> str:
    """Format messages into clean markdown conversation body."""
    parts = []
    for msg in messages:
        text = msg.get("text")
        if not text:
            continue
        if msg["role"] == "user":
            parts.append(f"User: {text}")
        elif msg["role"] == "assistant":
            parts.append(f"Assistant: {text}")
    return "\n\n".join(parts)


def write_user_profile(output_dir: Path, profile: dict) -> Path:
    """Write user profile as a dedicated markdown file."""
    parts = []
    if profile.get("user_profile"):
        parts.append(f"## User Profile\n\n{profile['user_profile']}")
    if profile.get("user_instructions"):
        parts.append(f"## Custom Instructions\n\n{profile['user_instructions']}")

    content = f"""---
source: chatgpt
type: user_profile
---

# ChatGPT User Profile

{chr(10).join(parts)}
"""
    path = output_dir / "_user_profile.md"
    path.write_text(content, encoding="utf-8")
    return path


# ============================================================
# Streaming JSON Parser
# ============================================================

def stream_conversations(file_path: Path):
    """
    Yield conversations one at a time from a JSON array file.

    Uses ijson for true streaming if available (pip install ijson),
    falls back to full load otherwise.
    """
    try:
        import ijson
        with open(file_path, "rb") as f:
            for item in ijson.items(f, "item"):
                yield item
    except ImportError:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        yield from data


# ============================================================
# Main Conversion
# ============================================================

def convert(
    file_path: Path,
    output_dir: Path,
    overwrite: bool = False,
    part_size: int = 100,
    keep_code: bool = False,
    keep_markdown: bool = False,
) -> dict:
    """
    Convert conversations.json into clean individual markdown files.

    Returns stats dict with counts of what happened.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    stats = {
        "total": 0,
        "converted": 0,
        "skipped_dnr": 0,
        "skipped_empty": 0,
        "skipped_exists": 0,
    }
    user_profile = None
    seen_slugs: dict[str, int] = {}
    part_num = 1
    in_part = 0

    print(f"Reading: {file_path}")
    print(f"Output:  {output_dir}")
    print()

    for conversation in stream_conversations(file_path):
        stats["total"] += 1

        title = conversation.get("title", "Untitled")
        conversation_id = conversation.get("conversation_id", "")
        create_time = conversation.get("create_time")
        is_do_not_remember = conversation.get("is_do_not_remember", False)

        if is_do_not_remember:
            stats["skipped_dnr"] += 1
            continue

        # Timestamp
        timestamp = None
        date_str = "undated"
        if create_time:
            try:
                dt = datetime.fromtimestamp(create_time, tz=timezone.utc)
                timestamp = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                date_str = dt.strftime("%Y-%m-%d")
            except (ValueError, TypeError):
                pass

        # Parse messages
        mapping = conversation.get("mapping", {})
        current_node = conversation.get("current_node")
        messages = linearize_conversation(mapping, current_node=current_node)

        if not messages:
            stats["skipped_empty"] += 1
            continue

        # Extract user profile (first occurrence)
        if user_profile is None:
            for msg in messages:
                if msg["role"] == "profile" and msg.get("profile"):
                    user_profile = msg["profile"]
                    break

        # Filter text messages
        text_messages = [m for m in messages if m["role"] in ("user", "assistant") and m.get("text")]
        has_user = any(m["role"] == "user" for m in text_messages)

        if not text_messages or not has_user:
            stats["skipped_empty"] += 1
            continue

        # Build filename
        slug = slugify(title)
        base_slug = f"{date_str}_{slug}"

        if base_slug in seen_slugs:
            seen_slugs[base_slug] += 1
            base_slug = f"{base_slug}_{seen_slugs[base_slug]}"
        else:
            seen_slugs[base_slug] = 0

        # Place into part subdirectory
        part_dir = output_dir / f"part-{part_num:02d}"
        part_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{base_slug}.md"
        filepath = part_dir / filename

        if filepath.exists() and not overwrite:
            stats["skipped_exists"] += 1
            continue

        # Format markdown
        body = format_conversation_markdown(text_messages)

        frontmatter = f"""---
source: chatgpt
title: "{title.replace('"', '\\"')}"
conversation_id: "{conversation_id}"
timestamp: "{timestamp or ''}"
---"""

        md_content = f"{frontmatter}\n\n{title}\n\n{body}\n"

        filepath.write_text(md_content, encoding="utf-8")
        stats["converted"] += 1
        in_part += 1

        if in_part >= part_size:
            part_num += 1
            in_part = 0

        if stats["converted"] % 100 == 0:
            print(f"  {stats['converted']} conversations converted...")

    # Write user profile
    if user_profile:
        write_user_profile(output_dir, user_profile)
        print("  User profile extracted -> _user_profile.md")

    # Summary
    print()
    print(f"Done!")
    print(f"  Total conversations:  {stats['total']}")
    print(f"  Converted:            {stats['converted']}")
    print(f"  Skipped (do_not_rem): {stats['skipped_dnr']}")
    print(f"  Skipped (empty):      {stats['skipped_empty']}")
    if stats["skipped_exists"]:
        print(f"  Skipped (exists):     {stats['skipped_exists']}")
    print(f"  Parts:                {part_num} ({part_size} conversations each)")
    print(f"  Output:               {output_dir}/")

    return stats


def main():
    parser = argparse.ArgumentParser(
        description="Strip hidden garbage from ChatGPT conversation exports",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
What gets stripped:
  - Tool-call JSON blobs (search_query, cursor, click, path, args...)
  - Citation markers (citeturn0search5, turn2news45, turn1view0...)
  - Fullwidth bracket citations (【cite】【turn0search5】【】)
  - Unicode Private Use Area chars (U+E200-E202 — the ? boxes)
  - Entity annotations (entity["brand","Apple",1])
  - Hash-based source refs (citesearch_f620363b...)
  - Navigation markers (navlist...)
  - Standalone JSON lines embedded in text
  - Code blocks (tool invocations disguised as code)
  - Markdown bold (**) and heading (###) formatting (optional)

Examples:
  python chatgpt_export_cleaner.py ~/Downloads/conversations.json
  python chatgpt_export_cleaner.py conversations.json -o clean/
  python chatgpt_export_cleaner.py conversations.json --keep-markdown
  python chatgpt_export_cleaner.py conversations.json --keep-code
  python chatgpt_export_cleaner.py conversations.json --part-size 50
        """,
    )
    parser.add_argument(
        "file",
        type=Path,
        help="Path to ChatGPT conversations.json",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=Path("clean_conversations"),
        help="Output directory (default: clean_conversations/)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing output files",
    )
    parser.add_argument(
        "--part-size",
        type=int,
        default=100,
        help="Conversations per subdirectory (default: 100)",
    )
    parser.add_argument(
        "--keep-code",
        action="store_true",
        help="Keep code blocks (default: strip them — most are tool invocations)",
    )
    parser.add_argument(
        "--keep-markdown",
        action="store_true",
        help="Keep ** bold and ### heading formatting (default: strip them)",
    )

    args = parser.parse_args()

    if not args.file.exists():
        print(f"Error: File not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    convert(
        file_path=args.file,
        output_dir=args.output,
        overwrite=args.overwrite,
        part_size=args.part_size,
        keep_code=args.keep_code,
        keep_markdown=args.keep_markdown,
    )


if __name__ == "__main__":
    main()
