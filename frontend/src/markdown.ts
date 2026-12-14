import MarkdownIt from "markdown-it";

// HTML in Markdown is off, so rendered notes can't carry scripts or markup of their own;
// markdown-it also refuses javascript: and data: links.
const md = new MarkdownIt({ html: false, linkify: true, breaks: true });

const ATTACHMENT = /^attachment:([0-9a-f]{12})$/;
const KEY = /\b([A-Z][A-Z0-9]{1,9}-\d+)\b/g;

// Task keys in text (WEB-12) become links that open the task.
md.core.ruler.push("task_keys", (state) => {
  for (const block of state.tokens) {
    if (block.type !== "inline" || !block.children) continue;
    // "- [ ] item" and "- [x] item" show as boxes.
    const head = block.children[0];
    if (head?.type === "text") head.content = head.content.replace(/^\[( |x|X)\]\s/, (_m, x) => (x === " " ? "☐ " : "☑ "));
    const out = [];
    let inLink = 0;
    for (const tok of block.children) {
      if (tok.type === "link_open") inLink++;
      if (tok.type === "link_close") inLink--;
      if (tok.type !== "text" || inLink || !KEY.test(tok.content)) {
        out.push(tok);
        continue;
      }
      KEY.lastIndex = 0;
      let last = 0;
      for (const m of tok.content.matchAll(KEY)) {
        const at = m.index ?? 0;
        if (at > last) {
          const t = new state.Token("text", "", 0);
          t.content = tok.content.slice(last, at);
          out.push(t);
        }
        const open = new state.Token("link_open", "a", 1);
        open.attrs = [["href", `?task=${m[1]}`], ["data-task", m[1]], ["class", "task-link"]];
        const text = new state.Token("text", "", 0);
        text.content = m[1];
        out.push(open, text, new state.Token("link_close", "a", -1));
        last = at + m[1].length;
      }
      if (last < tok.content.length) {
        const t = new state.Token("text", "", 0);
        t.content = tok.content.slice(last);
        out.push(t);
      }
    }
    block.children = out;
  }
});

// Links to elsewhere open in a new tab.
const defaultOpen = md.renderer.rules.link_open ?? ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  const href = tokens[idx].attrGet("href") ?? "";
  const file = ATTACHMENT.exec(href);
  if (file) {
    // [name](attachment:<id>) opens or downloads the attached file (see the Markdown component).
    tokens[idx].attrSet("href", "#");
    tokens[idx].attrSet("data-attachment-link", file[1]);
  } else if (/^https?:/i.test(href)) {
    tokens[idx].attrSet("target", "_blank");
    tokens[idx].attrSet("rel", "noopener noreferrer");
  }
  return defaultOpen(tokens, idx, options, env, self);
};

// ![caption](attachment:<id>) shows a file attached to the task. Attachments need the API key,
// so the image is drawn without a src here and the Markdown component fills it in.
const defaultImage = md.renderer.rules.image ?? ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const tok = tokens[idx];
  const m = ATTACHMENT.exec(tok.attrGet("src") ?? "");
  if (!m) return defaultImage(tokens, idx, options, env, self);
  const alt = md.utils.escapeHtml(self.renderInlineAsText(tok.children ?? [], options, env));
  return `<img class="md-attachment" data-attachment="${m[1]}" alt="${alt}" title="${alt}">`;
};

export function render(text: string): string {
  return md.render(text || "");
}
