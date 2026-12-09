"""Load, validate and render an ontology domain.

Layout:  ontology/<domain>/domain.yaml
         ontology/<domain>/entities/*.yaml
         ontology/<domain>/metrics/*.yaml

Validate:  python -m harness.ontology ontology/claims
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

REQUIRED = {
    "domain": ["name", "description", "dialect"],
    "entity": ["name", "table", "role", "grain", "columns"],
    "metric": ["name", "label", "status", "entity", "definition", "sql"],
}


class Ontology:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.domain = yaml.safe_load((self.root / "domain.yaml").read_text())
        self.entities = self._load("entities")
        self.metrics = self._load("metrics")

    def _load(self, sub: str) -> dict[str, dict]:
        out = {}
        for f in sorted((self.root / sub).glob("*.yaml")):
            doc = yaml.safe_load(f.read_text())
            doc["_file"] = str(f)
            for j in doc.get("joins") or []:
                if True in j:  # YAML 1.1 parses a bare `on:` key as boolean true
                    j["on"] = j.pop(True)
            out[doc.get("name", f.stem)] = doc
        return out

    # ---------- validation ----------
    def validate(self) -> list[str]:
        errs: list[str] = []

        def need(doc: dict, kind: str, where: str):
            for k in REQUIRED[kind]:
                if doc.get(k) in (None, "", []):
                    errs.append(f"{where}: missing '{k}'")

        need(self.domain, "domain", "domain.yaml")
        for name, e in self.entities.items():
            need(e, "entity", e["_file"])
            if e.get("role") not in ("fact", "dimension"):
                errs.append(f"{e['_file']}: role must be fact or dimension")
            for c in e.get("columns", []):
                if not c.get("name") or not c.get("type"):
                    errs.append(f"{e['_file']}: every column needs name and type")
            for j in e.get("joins", []):
                if j.get("to") not in self.entities:
                    errs.append(f"{e['_file']}: join target '{j.get('to')}' is not an entity")
                if not j.get("on"):
                    errs.append(f"{e['_file']}: join to '{j.get('to')}' needs an 'on' condition")
        for name, m in self.metrics.items():
            need(m, "metric", m["_file"])
            if m.get("entity") not in self.entities:
                errs.append(f"{m['_file']}: entity '{m.get('entity')}' not found")
            if m.get("status") not in ("draft", "certified"):
                errs.append(f"{m['_file']}: status must be draft or certified")
            if m.get("status") == "certified" and not m.get("signed_off_by"):
                errs.append(f"{m['_file']}: certified metric needs signed_off_by")
            for d in m.get("depends_on", []):
                if d not in self.metrics:
                    errs.append(f"{m['_file']}: depends_on '{d}' is not a metric")
        return errs

    # ---------- rendering for prompts ----------
    def render_schema_only(self) -> str:
        """Bare table/column listing: what an agent gets with no ontology."""
        lines = []
        for e in self.entities.values():
            cols = ", ".join(f"{c['name']} {c['type']}" for c in e["columns"])
            lines.append(f"TABLE {e['table']} ({cols})")
        return "\n".join(lines)

    def render_full(self, include_drafts: bool = True) -> str:
        d = self.domain
        out = [f"# Domain: {d['name']}", d["description"], "", "## Conventions"]
        out += [f"- {c}" for c in d.get("conventions", [])]
        out += ["", "## Tables"]
        for e in self.entities.values():
            out.append(f"\n### {e['table']}  ({e['role']}; grain: {e['grain']})")
            if e.get("description"):
                out.append(e["description"])
            for c in e["columns"]:
                out.append(f"- {c['name']} ({c['type']}): {c.get('description', '')}")
            for j in e.get("joins", []):
                tgt = self.entities[j["to"]]["table"]
                out.append(f"- JOIN {tgt} ON {j['on']}  [{j.get('cardinality', '?')}]")
            for g in e.get("gotchas", []):
                out.append(f"- GOTCHA: {g}")
        out += ["", "## Metrics"]
        for m in self.metrics.values():
            if m["status"] == "draft" and not include_drafts:
                continue
            tag = "CERTIFIED" if m["status"] == "certified" else "DRAFT - flag as unverified"
            out.append(f"\n### {m['name']} - {m['label']}  [{tag}]")
            out.append(f"Definition: {m['definition']}")
            out.append(f"SQL: {m['sql']}")
            if m.get("how_to_compute"):
                out.append(f"How: {' '.join(str(m['how_to_compute']).split())}")
            if m.get("synonyms"):
                out.append(f"Also called: {', '.join(m['synonyms'])}")
        return "\n".join(out)


if __name__ == "__main__":
    onto = Ontology(sys.argv[1] if len(sys.argv) > 1 else "ontology/claims")
    problems = onto.validate()
    for p in problems:
        print("ERROR", p)
    print(f"{len(onto.entities)} entities, {len(onto.metrics)} metrics, {len(problems)} errors")
    sys.exit(1 if problems else 0)
