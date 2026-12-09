"""Context sources: where the agent's business knowledge comes from.

A context is a list of chunks of text. Any of these can supply one:

  ontology/claims              folder with domain.yaml -> the structured Jellyfishology format
  path/to/folder               any mix of .md .txt .yaml .yml .json .csv .sql files, searched recursively
  path/to/skills               skill folders (SKILL.md plus its reference files), one or many
  path/to/thing.skill          a packaged skill (.skill or .zip archive)
  path/to/file.md              a single file of any supported type
  py:package.module:function   your own loader (a wiki export, an API, a database, a context hub)

A custom loader returns a string, a list of strings, a list of dicts
({"id", "title", "text", optional "kind", "always"}), or a Context.

Markdown front matter is optional. When present, `title` (or `name`), `description`, `synonyms`,
`aliases`, `tags`, `kind` and `always: true` are used. A SKILL.md is read the same way: its name
becomes the title and its description is what the per-question search matches on most strongly.

Inspect a source, and see what would be sent for a question:

  python -m harness.context examples/context_mixed
  python -m harness.context examples/context_mixed --question "PMPM by client" --budget 1500
"""
from __future__ import annotations

import argparse
import csv
import importlib
import json
import math
import re
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

TEXT_EXT = {".md", ".markdown", ".txt"}
SUPPORTED = TEXT_EXT | {".yaml", ".yml", ".json", ".csv", ".sql"}
ARCHIVE_EXT = {".skill", ".zip"}
MAX_MEMBER = 2_000_000  # bytes; larger files inside an archive are skipped
SPLIT_OVER = 4000  # characters; longer Markdown files are split at headings
STOP = set("a an the of in on for to by is are was were what which how many much did does do each per and or "
           "with from at as that this it be have has had their its than then there any all show me give list".split())


def _tok(s: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", s.lower().replace("_", " ")):
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if len(w) > 1 and w not in STOP:
            out.append(w)
    return out


@dataclass
class Chunk:
    id: str
    title: str
    text: str
    kind: str = "page"
    always: bool = False  # always sent, whatever the question (conventions, house rules)

    def render(self) -> str:
        return f"### {self.title}\n{self.text.strip()}"


class Context:
    def __init__(self, name, chunks, schema=None, full_text=None, errors=None):
        self.name, self.chunks, self.schema = name, list(chunks), schema
        self._full, self.errors = full_text, list(errors or [])

    def validate(self) -> list[str]:
        return self.errors + ([] if self.chunks else [f"context '{self.name}' has no content"])

    def size(self) -> int:
        return sum(len(c.text) for c in self.chunks)

    def schema_only(self):
        """Bare table/column listing if this source has one, else None."""
        return self.schema

    def full(self) -> str:
        return self._full or "\n\n".join(c.render() for c in self.chunks)

    def select(self, question: str, budget: int):
        """Return (text, chunk ids). Everything if it fits the budget, else the most relevant chunks."""
        if self.size() <= budget:
            return self.full(), [c.id for c in self.chunks]
        docs = [Counter(_tok(c.text) + _tok(c.title) * 3) for c in self.chunks]
        n, avg = len(docs), sum(sum(d.values()) for d in docs) / max(1, len(docs))
        df = Counter(t for d in docs for t in d)
        scores = []
        for d in docs:
            ln, s = sum(d.values()), 0.0
            for t in set(_tok(question)):
                if t in d:
                    idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                    s += idf * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * ln / avg))
            scores.append(s)
        order = sorted(range(n), key=lambda i: (not self.chunks[i].always, -scores[i], i))
        picked, used = set(), 0
        for i in order:
            size = len(self.chunks[i].text)
            if used + size <= budget or (self.chunks[i].always and not picked):
                picked.add(i)
                used += size
        keep = [c for i, c in enumerate(self.chunks) if i in picked]
        return "\n\n".join(c.render() for c in keep), [c.id for c in keep]


# ---------- structured YAML (Jellyfishology) ----------
def _from_ontology(name, path) -> Context:
    from .ontology import Ontology

    onto = Ontology(path)
    d = onto.domain
    chunks = [Chunk("domain", f"Domain: {d.get('name', '')}",
                    f"{d.get('description', '')}\nConventions:\n" + "\n".join(f"- {c}" for c in d.get("conventions", [])),
                    "conventions", always=True)]
    for e in onto.entities.values():
        lines = [f"{e['table']} ({e['role']}; grain: {e['grain']})", e.get("description", "")]
        lines += [f"- {c['name']} ({c['type']}): {c.get('description', '')}" for c in e["columns"]]
        lines += [f"- JOIN {onto.entities[j['to']]['table']} ON {j['on']} [{j.get('cardinality', '?')}]"
                  for j in e.get("joins", []) if j.get("to") in onto.entities]
        lines += [f"- GOTCHA: {g}" for g in e.get("gotchas", [])]
        chunks.append(Chunk(f"entity:{e['name']}", f"Table {e['table']}", "\n".join(lines), "entity"))
    for m in onto.metrics.values():
        tag = "CERTIFIED" if m["status"] == "certified" else "DRAFT - flag as unverified"
        lines = [f"[{tag}] Definition: {m['definition']}", f"SQL: {m['sql']}"]
        if m.get("how_to_compute"):
            lines.append("How: " + " ".join(str(m["how_to_compute"]).split()))
        if m.get("synonyms"):
            lines.append("Also called: " + ", ".join(m["synonyms"]))
        chunks.append(Chunk(f"metric:{m['name']}", f"Metric {m['name']} - {m['label']}", "\n".join(lines), "metric"))
    return Context(name, chunks, schema=onto.render_schema_only(), full_text=onto.render_full(), errors=onto.validate())


# ---------- loose files ----------
def _front_matter(text):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            try:
                meta = yaml.safe_load(text[3:end]) or {}
                if isinstance(meta, dict):
                    return meta, text[end + 4:].lstrip("\n")
            except yaml.YAMLError:
                pass
    return {}, text


def _text_chunks(rel, text, skill=None):
    meta, body = _front_matter(text)
    is_skill = Path(rel).name.lower() == "skill.md"
    title = str(meta.get("title") or meta.get("name") or Path(rel).stem.replace("_", " ").replace("-", " "))
    if is_skill:
        title = f"Skill: {title}"
    elif skill:
        title = f"Skill: {skill} > {title}"
    if meta.get("description"):
        body = f"Summary: {' '.join(str(meta['description']).split())}\n\n{body}"
    extra = []
    for key in ("synonyms", "aliases", "tags"):
        if meta.get(key):
            vals = meta[key] if isinstance(meta[key], list) else [meta[key]]
            extra.append(f"{key.title()}: " + ", ".join(map(str, vals)))
    tail = ("\n" + "\n".join(extra)) if extra else ""
    kind, always = str(meta.get("kind", "skill" if is_skill or skill else "page")), bool(meta.get("always", False))
    if len(body) <= SPLIT_OVER:
        return [Chunk(rel, title, body + tail, kind, always)]
    parts, head, buf = [], title, []
    for line in body.splitlines():
        m = re.match(r"^#{1,3}\s+(.*)", line)
        if m and buf and any(b.strip() for b in buf):
            parts.append((head, "\n".join(buf)))
            buf = []
        if m:
            head = f"{title} > {m.group(1).strip()}"
        buf.append(line)
    if any(b.strip() for b in buf):
        parts.append((head, "\n".join(buf)))
    return [Chunk(f"{rel}#{i + 1}", h, t + tail, kind, always) for i, (h, t) in enumerate(parts)]


def _data_chunks(rel, data):
    def title_of(obj, fallback):
        if isinstance(obj, dict):
            for k in ("title", "label", "name", "id"):
                if obj.get(k):
                    return str(obj[k])
        return fallback

    stem = Path(rel).stem
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
        return [Chunk(f"{rel}#{i + 1}", f"{stem}: {title_of(x, str(i + 1))}",
                      yaml.safe_dump(x, sort_keys=False, allow_unicode=True), "data") for i, x in enumerate(data)]
    return [Chunk(rel, title_of(data, stem), yaml.safe_dump(data, sort_keys=False, allow_unicode=True), "data",
                  bool(isinstance(data, dict) and data.get("always")))]


def _pick(header, names):
    low = {h.lower().strip(): h for h in header}
    return next((low[n] for n in names if n in low), None)


def _csv_chunks(rel, text):
    """A data dictionary (table, column, type, description) becomes one chunk per table plus a schema."""
    rows = list(csv.DictReader(text.splitlines()))
    if not rows:
        return [], None
    header = list(rows[0].keys())
    t = _pick(header, ["table", "table_name", "tablename", "entity"])
    c = _pick(header, ["column", "column_name", "field", "name"])
    ty = _pick(header, ["type", "data_type", "datatype"])
    de = _pick(header, ["description", "desc", "comment", "definition"])
    if not (t and c):
        body = "\n".join("; ".join(f"{k}: {v}" for k, v in r.items() if v) for r in rows[:500])
        return [Chunk(rel, Path(rel).stem, body, "data")], None
    tables = {}
    for r in rows:
        tables.setdefault(r[t].strip(), []).append(r)
    chunks, schema = [], []
    for name, rs in tables.items():
        lines = [f"- {r[c]} ({r.get(ty) or '?'}): {r.get(de) or ''}".rstrip(": ") for r in rs]
        chunks.append(Chunk(f"{rel}#{name}", f"Table {name}", "\n".join(lines), "entity"))
        schema.append(f"TABLE {name} (" + ", ".join(f"{r[c]} {r.get(ty) or ''}".strip() for r in rs) + ")")
    return chunks, "\n".join(schema)


def _read_archive(path, prefix=""):
    out = []
    with zipfile.ZipFile(path) as z:
        for info in sorted(z.infolist(), key=lambda x: x.filename):
            p = Path(info.filename)
            if info.is_dir() or p.suffix.lower() not in SUPPORTED or info.file_size > MAX_MEMBER:
                continue
            if any(part.startswith(".") or part == "__MACOSX" for part in p.parts):
                continue
            out.append((prefix + p.as_posix(), z.read(info).decode("utf-8-sig", errors="replace")))
    return out


def _collect(root: Path):
    """Yield (relative name, text) for every supported file under a folder, file or archive."""
    items, errors = [], []
    if root.is_file():
        files, base = [root], root.parent
    else:
        base = root
        files = sorted(f for f in root.rglob("*") if f.is_file()
                       and f.suffix.lower() in SUPPORTED | ARCHIVE_EXT
                       and not any(p.startswith(".") for p in f.relative_to(root).parts))
    for f in files:
        rel = f.relative_to(base).as_posix()
        try:
            if f.suffix.lower() in ARCHIVE_EXT:
                items += _read_archive(f, prefix=rel + "!/")
            else:
                items.append((rel, f.read_text(encoding="utf-8-sig")))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{rel}: could not read ({type(e).__name__}: {e})")
    return items, errors


def _from_files(name, path) -> Context:
    root = Path(path)
    if not root.exists():
        return Context(name, [], errors=[f"context '{name}': path not found: {path}"])
    items, errors = _collect(root)
    # a folder that holds a SKILL.md is a skill; its other files are that skill's references
    skills = {}
    for rel, text in items:
        if Path(rel).name.lower() == "skill.md":
            meta, _ = _front_matter(text)
            folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
            skills[folder] = str(meta.get("name") or Path(folder.rstrip("!")).name or root.stem)

    def skill_of(rel):
        best = None
        for folder in skills:
            if (folder == "" or rel.startswith(folder + "/")) and (best is None or len(folder) > len(best)):
                best = folder
        return skills[best] if best is not None else None

    chunks, schemas = [], []
    for rel, text in items:
        try:
            ext = Path(rel).suffix.lower()
            if ext in TEXT_EXT:
                chunks += _text_chunks(rel, text, skill_of(rel))
            elif ext in (".yaml", ".yml"):
                chunks += _data_chunks(rel, yaml.safe_load(text))
            elif ext == ".json":
                chunks += _data_chunks(rel, json.loads(text))
            elif ext == ".csv":
                cs, schema = _csv_chunks(rel, text)
                chunks += cs
                if schema:
                    schemas.append(schema)
            elif ext == ".sql":
                chunks.append(Chunk(rel, f"SQL: {Path(rel).stem}", text, "sql"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{rel}: could not parse ({type(e).__name__}: {e})")
    chunks = [c for c in chunks if c.text.strip()]
    return Context(name, chunks, schema="\n".join(schemas) or None, errors=errors)


def _from_python(name, spec) -> Context:
    mod, _, fn = spec.partition(":")
    result = getattr(importlib.import_module(mod), fn or "load")()
    if isinstance(result, Context):
        result.name = name
        return result
    if isinstance(result, str):
        result = [result]
    chunks = []
    for i, item in enumerate(result):
        if isinstance(item, str):
            chunks.append(Chunk(f"{name}#{i + 1}", f"{name} {i + 1}", item))
        else:
            chunks.append(Chunk(str(item.get("id", f"{name}#{i + 1}")), str(item.get("title", item.get("id", i + 1))),
                                str(item["text"]), str(item.get("kind", "page")), bool(item.get("always", False))))
    return Context(name, chunks)


def parse_spec(arg: str, default_name="ontology"):
    """'name=spec' -> (name, spec). A bare spec gets default_name."""
    m = re.match(r"^([A-Za-z][\w-]*)=(.+)$", arg)
    return (m.group(1), m.group(2)) if m else (default_name, arg)


def load(spec: str, name: str = "ontology") -> Context:
    kind, _, rest = spec.partition(":")
    if kind == "py" and rest:
        return _from_python(name, rest)
    if kind == "yaml" and rest:
        return _from_ontology(name, rest)
    if kind in ("dir", "md", "skill", "skills", "json", "csv", "file") and rest:
        return _from_files(name, rest)
    if (Path(spec) / "domain.yaml").is_file():
        return _from_ontology(name, spec)
    return _from_files(name, spec)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--question", help="show which chunks would be sent for this question")
    ap.add_argument("--budget", type=int, default=40000, help="character budget per question")
    a = ap.parse_args()
    nm, sp = parse_spec(a.spec)
    ctx = load(sp, nm)
    problems = ctx.validate()
    for p in problems:
        print("ERROR", p)
    kinds = Counter(c.kind for c in ctx.chunks)
    print(f"{len(ctx.chunks)} chunks, {ctx.size():,} characters ({', '.join(f'{v} {k}' for k, v in kinds.items())}); "
          f"table schema: {'yes' if ctx.schema_only() else 'no'}; {len(problems)} errors")
    if a.question:
        text, ids = ctx.select(a.question, a.budget)
        print(f"For that question: {len(ids)} of {len(ctx.chunks)} chunks, {len(text):,} characters")
        for i in ids:
            print("  -", i)
    sys.exit(1 if problems else 0)
