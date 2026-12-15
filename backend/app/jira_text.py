"""Jira text to Markdown (AMY-57).

Jira Cloud's API gives descriptions and comments as Atlassian Document Format (ADF, a JSON
tree); its CSV export gives them as Jira wiki markup. Both become Markdown here, the way
Tasks stores them. Pictures attached to the issue become ``![name](attachment:<id>)`` once the
file is attached here; links to the old Jira site's issues become ``/browse/KEY-1``, which
Tasks opens through the issue's kept Jira key.
"""

import re

Files = dict[str, str]  # attachment file name -> attachment id here


def _browse(url: str, site: str | None) -> str:
    """A link to an issue on the old Jira site points here instead."""
    if site:
        m = re.match(re.escape(site.rstrip("/")) + r"/browse/([A-Z][A-Z0-9_]+-\d+)\b", url)
        if m:
            return f"/browse/{m[1]}"
    return url


def _escape_link_text(text: str) -> str:
    return text.replace("[", "\\[").replace("]", "\\]")


# ---- ADF ----


def adf_to_md(doc, files: Files | None = None, site: str | None = None) -> str:
    """An ADF document (or None, or already a string) as Markdown."""
    if doc is None:
        return ""
    if isinstance(doc, str):
        return doc
    out = _Adf(files or {}, site).blocks(doc.get("content") or [])
    return re.sub(r"\n{3,}", "\n\n", out).strip()


class _Adf:
    def __init__(self, files: Files, site: str | None):
        self.files = files
        self.site = site

    def blocks(self, nodes: list, indent: str = "") -> str:
        parts = [self.block(n, indent) for n in nodes]
        return "\n\n".join(p for p in parts if p.strip())

    def block(self, n: dict, indent: str = "") -> str:
        kind = n.get("type")
        content = n.get("content") or []
        attrs = n.get("attrs") or {}
        if kind == "paragraph":
            return indent + self.inline(content).replace("\n", "\n" + indent)
        if kind == "heading":
            level = min(max(int(attrs.get("level") or 1), 1), 6)
            return f"{indent}{'#' * level} {self.inline(content)}"
        if kind in ("bulletList", "orderedList", "taskList"):
            return self.list(n, indent)
        if kind == "codeBlock":
            lang = attrs.get("language") or ""
            code = "".join(c.get("text", "") for c in content)
            fence = "````" if "```" in code else "```"
            body = f"{fence}{lang}\n{code}\n{fence}"
            return "\n".join(indent + line for line in body.split("\n"))
        if kind == "blockquote":
            inner = self.blocks(content)
            return "\n".join(f"{indent}> {line}".rstrip() for line in inner.split("\n"))
        if kind == "panel":
            label = {
                "info": "Info",
                "note": "Note",
                "warning": "Warning",
                "error": "Error",
                "success": "Success",
                "tip": "Tip",
            }.get(attrs.get("panelType"), "Note")
            inner = self.blocks(content)
            lines = [f"**{label}:**", *inner.split("\n")]
            return "\n".join(f"{indent}> {line}".rstrip() for line in lines)
        if kind == "rule":
            return indent + "---"
        if kind == "table":
            return self.table(n)
        if kind in ("mediaSingle", "mediaGroup"):
            return "\n\n".join(indent + self.media(c) for c in content if c.get("type") == "media")
        if kind == "media":
            return indent + self.media(n)
        if kind in ("expand", "nestedExpand"):
            title = attrs.get("title") or "Details"
            return f"{indent}**{title}**\n\n{self.blocks(content, indent)}"
        if kind in ("blockCard", "embedCard"):
            url = _browse(attrs.get("url") or "", self.site)
            return f"{indent}<{url}>" if url.startswith("http") else f"{indent}[{url}]({url})"
        if kind == "decisionList":
            return "\n".join(
                f"{indent}- Decision: {self.inline(c.get('content') or [])}" for c in content
            )
        if content:  # anything newer: keep its text
            return self.blocks(content, indent) if _has_blocks(content) else self.inline(content)
        return ""

    def list(self, n: dict, indent: str) -> str:
        kind = n["type"]
        start = int((n.get("attrs") or {}).get("order") or 1)
        lines = []
        for i, item in enumerate(n.get("content") or []):
            if kind == "orderedList":
                mark = f"{start + i}. "
            elif kind == "taskList":
                done = (item.get("attrs") or {}).get("state") == "DONE"
                mark = f"- [{'x' if done else ' '}] "
            else:
                mark = "- "
            pad = indent + " " * len(mark)
            kids = item.get("content") or []
            if item.get("type") == "taskItem":
                text = self.inline(kids)
                lines.append(indent + mark + text)
                continue
            first, *rest = kids or [{"type": "paragraph"}]
            head = self.block(first, "") if first.get("type") == "paragraph" else ""
            if head:
                lines.append(indent + mark + head.replace("\n", "\n" + pad))
            else:
                lines.append(indent + mark.rstrip())
                rest = kids
            for child in rest:
                lines.append(self.block(child, pad))
        return "\n".join(lines)

    def table(self, n: dict) -> str:
        rows = []
        for row in n.get("content") or []:
            cells = []
            for cell in row.get("content") or []:
                text = self.blocks(cell.get("content") or []).replace("\n\n", "<br>")
                cells.append(text.replace("\n", " ").replace("|", "\\|"))
            rows.append(cells)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(lines)

    def media(self, n: dict) -> str:
        attrs = n.get("attrs") or {}
        name = attrs.get("alt") or attrs.get("name") or ""
        aid = self.files.get(name)
        if aid:
            return f"![{_escape_link_text(name)}](attachment:{aid})"
        if attrs.get("type") == "external" and attrs.get("url"):
            return f"![{_escape_link_text(name or 'image')}]({attrs['url']})"
        return f"*(picture: {name or 'not imported'})*"

    def inline(self, nodes: list) -> str:
        out = []
        for n in nodes:
            kind = n.get("type")
            attrs = n.get("attrs") or {}
            if kind == "text":
                out.append(self.marks(n.get("text", ""), n.get("marks") or []))
            elif kind == "hardBreak":
                out.append("  \n")
            elif kind == "mention":
                out.append(attrs.get("text") or "@someone")
            elif kind == "emoji":
                out.append(attrs.get("text") or attrs.get("shortName") or "")
            elif kind == "inlineCard":
                url = _browse(attrs.get("url") or "", self.site)
                key = url.rsplit("/", 1)[-1] if url.startswith("/browse/") else url
                out.append(f"[{key}]({url})" if url else "")
            elif kind == "date":
                import datetime as dt

                try:
                    ts = int(attrs.get("timestamp")) / 1000
                    out.append(dt.datetime.fromtimestamp(ts, dt.UTC).date().isoformat())
                except (TypeError, ValueError):
                    pass
            elif kind == "status":
                out.append(f"`{attrs.get('text', '')}`")
            elif kind in ("media", "mediaInline"):
                out.append(self.media(n))
            elif n.get("content"):
                out.append(self.inline(n["content"]))
            elif n.get("text"):
                out.append(n["text"])
        return "".join(out)

    def marks(self, text: str, marks: list) -> str:
        if not text:
            return ""
        kinds = {m.get("type"): m.get("attrs") or {} for m in marks}
        if "code" in kinds:
            tick = "``" if "`" in text else "`"
            text = f"{tick}{text}{tick}"
        else:
            text = re.sub(r"([\\*_`\[\]])", r"\\\1", text)
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()) :]
        core = text.strip()
        if core:
            if "strong" in kinds:
                core = f"**{core}**"
            if "em" in kinds:
                core = f"*{core}*"
            if "strike" in kinds:
                core = f"~~{core}~~"
        text = lead + core + trail
        if "link" in kinds and kinds["link"].get("href"):
            href = _browse(kinds["link"]["href"], self.site)
            text = f"[{text}]({href})"
        return text


def _has_blocks(nodes: list) -> bool:
    inline = {
        "text",
        "hardBreak",
        "mention",
        "emoji",
        "inlineCard",
        "date",
        "status",
        "mediaInline",
    }
    return any(n.get("type") not in inline for n in nodes)


# ---- wiki markup (the CSV export) ----

_WIKI_LINK = re.compile(r"\[([^\[\]|]+)\|([^\[\]]+)\]|\[((?:https?://|mailto:)[^\[\]\s]+)\]")
_WIKI_IMAGE = re.compile(r"!([^!\s|][^!|\n]*?)(?:\|[^!\n]*)?!")
_WIKI_MENTION = re.compile(r"\[~(?:accountid:)?([^\]]+)\]")


def wiki_to_md(text: str | None, files: Files | None = None, site: str | None = None) -> str:
    """Jira wiki markup as Markdown: headings, bold and italic, lists, code, quotes, tables,
    links and pictures. Anything else stays as written."""
    if not text:
        return ""
    files = files or {}
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        block = re.match(r"\s*\{(code|noformat)(?::([^}]*))?\}(.*)$", line)
        if block:
            kind, opts, rest = block.groups()
            lang = ""
            if kind == "code" and opts:
                first = opts.split("|")[0]
                lang = first if "=" not in first else ""
            body: list[str] = []
            end = "{" + kind + "}"
            if end in rest:
                body.append(rest.split(end, 1)[0])
            else:
                if rest:
                    body.append(rest)
                i += 1
                while i < len(lines) and end not in lines[i]:
                    body.append(lines[i])
                    i += 1
                if i < len(lines):
                    before = lines[i].split(end, 1)[0]
                    if before:
                        body.append(before)
            out += [f"```{lang}", *body, "```"]
            i += 1
            continue
        quote = re.match(r"\s*\{quote\}(.*)$", line)
        if quote:
            body = []
            rest = quote[1]
            while True:
                if "{quote}" in rest:
                    body.append(rest.split("{quote}", 1)[0])
                    break
                body.append(rest)
                i += 1
                if i >= len(lines):
                    break
                rest = lines[i]
            out += ["> " + _wiki_inline(b, files, site) if b else ">" for b in body]
            i += 1
            continue
        if re.match(r"\s*\{(panel|info|note|tip|warning)(?::[^}]*)?\}\s*$", line):
            i += 1  # panel edges; what's inside stays
            continue
        out.append(_wiki_line(line, files, site))
        i += 1
    md = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _wiki_line(line: str, files: Files, site: str | None) -> str:
    h = re.match(r"\s*h([1-6])\.\s+(.*)$", line)
    if h:
        return "#" * int(h[1]) + " " + _wiki_inline(h[2], files, site)
    if re.match(r"\s*bq\.\s+", line):
        return "> " + _wiki_inline(re.sub(r"\s*bq\.\s+", "", line, count=1), files, site)
    if line.strip() == "----":
        return "---"
    # "* item", "** nested", "# numbered", "- item" (a space after the marks, so *bold* isn't).
    lst = re.match(r"\s*([*#]+|-)\s+(.*)$", line)
    if lst:
        depth = len(lst[1]) - 1
        mark = "1." if lst[1][-1] == "#" else "-"
        return "   " * depth + f"{mark} " + _wiki_inline(lst[2], files, site)
    bare = line.strip()
    if bare.startswith("||") or (bare.startswith("|") and bare.endswith("|")):
        header = line.lstrip().startswith("||")
        cells = [c.strip() for c in re.split(r"\|\|?", line.strip().strip("|"))]
        row = "| " + " | ".join(_wiki_inline(c, files, site) for c in cells) + " |"
        return row + ("\n|" + " --- |" * len(cells) if header else "")
    return _wiki_inline(line, files, site)


def _wiki_inline(text: str, files: Files, site: str | None) -> str:
    codes: list[str] = []

    def keep(m):
        codes.append(m[1])
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"\{\{(.+?)\}\}", keep, text)

    def image(m):
        name = m[1].strip()
        aid = files.get(name)
        if aid:
            return f"![{_escape_link_text(name)}](attachment:{aid})"
        if name.startswith("http"):
            return f"![image]({name})"
        return f"*(picture: {name})*"

    text = _WIKI_IMAGE.sub(image, text)
    text = re.sub(r"\[\^([^\]]+)\]", lambda m: f"*(file: {m[1]})*", text)
    text = _WIKI_MENTION.sub(lambda m: "@" + m[1], text)

    def link(m):
        if m[3]:
            url = _browse(m[3], site)
            return f"<{url}>" if url.startswith("http") else f"[{url.rsplit('/', 1)[-1]}]({url})"
        label, url = m[1], m[2].strip()
        return f"[{label}]({_browse(url, site)})"

    text = _WIKI_LINK.sub(link, text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"**\1**", text)
    text = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"*\1*", text)
    text = re.sub(r"(?<![\w-])-(?=\S)([^-\n]+?)(?<=\S)-(?![\w-])", r"~~\1~~", text)
    text = re.sub(r"\{color(?::[^}]*)?\}", "", text)
    text = re.sub(r"\\\\\s*", "  \n", text)
    return re.sub("\x00(\\d+)\x00", lambda m: f"`{codes[int(m[1])]}`", text)
