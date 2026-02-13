# chatgpt-export-cleaner

Clean up ChatGPT conversation exports for downstream use.

OpenAI's data export gives you a `conversations.json` with your full conversation history. The raw export includes internal metadata that's useful for ChatGPT's UI but gets in the way if you want to use the text for search, LLM ingestion, or archival. Here's what's typically embedded:

| What | Count* | Example |
|------|--------|---------|
| Tool-call JSON blobs | ~30,000 blocks | `{"search_query": [...], "response_length": "short"}` |
| Citation markers | ~32,000 | `citeturn0search5`, `turn2news45`, `turn1view0` |
| Fullwidth bracket citations | ~167,000 chars | `【cite】【turn0search5】【】` |
| Private Use Area Unicode | ~167,000 chars | U+E200, U+E201, U+E202 (the `?` boxes) |
| Entity annotations | ~2,300 | `entity["brand","Apple",1]` |
| Hash-based source refs | varies | `citesearch_f620363b7738446e9...` |
| Navigation markers | varies | `navlistRecent Copilot developments...` |
| Markdown formatting | ~1,300,000 chars | `**bold**`, `### headings` |

*\*Counts from a real ~700MB export with ~2,900 conversations.*

## What it does

Takes `conversations.json` → outputs clean markdown files, one per conversation, with YAML frontmatter. Internal metadata is stripped, leaving just the conversation text.

```
clean_conversations/
├── _user_profile.md
├── part-01/
│   ├── 2025-06-01_conversation-title.md
│   ├── 2025-06-02_another-topic.md
│   └── ...
├── part-02/
│   └── ...
```

## Usage

```bash
# Basic — reads conversations.json, outputs to clean_conversations/
python chatgpt_export_cleaner.py conversations.json

# Custom output directory
python chatgpt_export_cleaner.py conversations.json -o my_clean_chats/

# Keep markdown formatting (bold, headings)
python chatgpt_export_cleaner.py conversations.json --keep-markdown

# Keep code blocks (most are tool invocations, but some are real)
python chatgpt_export_cleaner.py conversations.json --keep-code

# Overwrite existing output
python chatgpt_export_cleaner.py conversations.json --overwrite

# Control conversations per subdirectory (default: 100)
python chatgpt_export_cleaner.py conversations.json --part-size 50
```

## Getting your export

1. Go to [ChatGPT Settings → Data controls → Export data](https://chatgpt.com/#settings/DataControls)
2. Click "Export" and wait for the email
3. Download and unzip — you'll find `conversations.json`

## What gets stripped

### Tool-call JSON

ChatGPT stores internal tool invocations as `content_type: "code"` with JSON payloads. These represent search queries, browser actions, and tool routing — not user code:

```json
{"search_query": ["best noise cancelling headphones 2025"], "response_length": "short"}
{"open": "https://example.com", "response_length": "long"}
{"cursor": {"loc": 42}, "click": {"button": "left"}}
{"path": "/Parallel/link_abc/web_search_preview", "args": "..."}
```

### Citation markers

ChatGPT's web search leaves behind citation references in multiple formats:

- Inline: `citeturn0search5`
- Bare: `turn0search5turn0search17`
- Bracketed: `【cite】【turn0search5】【】`
- News: `【navlist】Recent developments【turn2news45】`
- Views: `turn1view0`, `turn5view2`
- Hash-based: `citesearch_f620363b7738446e980d09ee3434f5f0_gulfnews`

### Entity annotations

Internal entity markup included in the export data:

```
entity["brand","Apple",1]
entity["software","Google Chrome",0]
```

### Private Use Area Unicode

Characters U+E200, U+E201, U+E202 from the Unicode Private Use Area, used internally by ChatGPT. They render as `?`-in-a-box in terminals and as blank squares in most editors.

### Markdown formatting (optional)

`**bold**` and `### headings` — ChatGPT uses rich markdown formatting in responses. In a large export this can add up to over a million formatting characters. Useful for reading, unnecessary for LLM ingestion or plain-text search. Stripped by default, use `--keep-markdown` to preserve.

### Code blocks (optional)

Most `content_type: "code"` entries are tool invocations, not actual code you discussed. Stripped by default, use `--keep-code` to preserve non-tool-call code.

## Requirements

- Python 3.10+
- No dependencies required
- Optional: `pip install ijson` for streaming large files (otherwise loads entire JSON into memory)

## How it handles conversation trees

ChatGPT conversations are stored as trees (because of edits and regenerations). This tool follows the **active branch** — the path the user last interacted with — by walking from `current_node` up through parent pointers. You get the conversation as you last saw it, not every abandoned branch.

## Output format

Each conversation becomes a markdown file with YAML frontmatter:

```markdown
---
source: chatgpt
title: "How to set up Docker"
conversation_id: "abc-123-def"
timestamp: "2025-06-01T14:30:00Z"
---

How to set up Docker

User: How do I set up Docker on Ubuntu?
Assistant: First, update your package list and install Docker...
```

Conversations marked as "do not remember" in ChatGPT are automatically skipped.

## Credits

Built by [@zdjuna](https://github.com/zdjuna) and [Claude](https://claude.ai) (Anthropic), who wrote most of the code and then had to document every strain of citation markup like an epidemiologist cataloguing a new virus.

## License

MIT
