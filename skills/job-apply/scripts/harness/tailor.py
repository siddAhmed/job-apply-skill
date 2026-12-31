#!/usr/bin/env python3
"""Tailor the master resume (main.tex) to a job description WITHOUT inventing facts.

It only reorders true content: Technical Skills lines, Experience bullets, Project blocks
and the bullets inside each project. Every resulting .tex is verified to contain exactly
the same content lines as main.tex (order changed only). The tailored .tex is compiled to
PDF with <skill_dir>/scripts/build_resume.sh and verified with pdftotext.

Usage:
    python <skill_dir>/scripts/harness/tailor.py --job-json resumes/<id>-<slug>/job.json [--out-dir DIR]
"""
import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from lib import ROOT, SCRIPTS_DIR, DEFAULT_RESUME_NAME

MAIN_TEX = ROOT / "main.tex"


def find_bash():
    for cand in (r"C:/Program Files/Git/bin/bash.exe", r"C:/Program Files/Git/usr/bin/bash.exe"):
        if Path(cand).exists():
            return cand
    return "bash"

STOP = set("""a an the and or of to in for with on at by from as is are be been being will would can could should
this that these those you your we our they their it its he she his her them who whom which what when where why how
not no yes all any each every some such than then so if but about into over under more most other others same
role team work working works experience years year strong ability able across using use used build building built
including include includes required requirement requirements responsibilities preferred plus etc via per within
must have has had do does did done have also may might need needs new good great help helps high well like
india remote hybrid onsite office company companies candidate candidates job jobs position apply application
one two three four five six seven eight nine ten will ensure ensure like want wants looking join joining
""".split())

# Skills/phrases that matter a lot for this candidate; phrase -> weight
BOOST_PHRASES = {
    "rag": 4, "graphrag": 5, "retrieval augmented": 4, "retrieval-augmented": 4,
    "langchain": 4, "langgraph": 4, "llamaindex": 4, "fastapi": 4, "vercel ai sdk": 3,
    "next.js": 3, "nextjs": 3, "react": 3, "node.js": 3, "express": 2, "typescript": 3,
    "javascript": 2, "python": 4, "golang": 3, "go ": 1, "sql": 3, "postgresql": 3, "postgres": 3,
    "mysql": 2, "redis": 3, "azure": 3, "openai": 4, "azure openai": 4, "azure ai foundry": 3,
    "llm": 4, "llms": 4, "agentic": 5, "multi-agent": 5, "ai agent": 5, "agents": 4, "agent": 4,
    "prompt engineering": 3, "prompt": 2, "embeddings": 3, "embedding": 3, "vector": 3,
    "semantic search": 4, "hybrid search": 3, "reranking": 3, "query decomposition": 3,
    "evaluation": 3, "benchmarking": 3, "hallucination": 2, "guardrails": 3, "observability": 2,
    "terraform": 3, "docker": 3, "kubernetes": 3, "ci/cd": 3, "azure devops": 3, "aws": 2, "gcp": 2,
    "entra id": 2, "key vault": 2, "microservices": 2, "rest api": 3, "apis": 2, "api": 2,
    "mlops": 3, "fine-tuning": 3, "finetuning": 3, "fine tuning": 3, "machine learning": 3,
    "deep learning": 2, "nlp": 3, "pandas": 2, "numpy": 2, "pytorch": 2, "tensorflow": 2,
    "supabase": 2, "pgvector": 2, "cosmosdb": 2, "azure ai search": 3, "monaco": 1, "peerjs": 1,
    "puppeteer": 1, "selenium": 1, "discord": 1, "claude code": 3, "spec driven": 3,
    "spec-driven": 3, "sdd": 2, "mcp": 3, "a2a": 2, "sharepoint": 2, "graph api": 2,
    "function calling": 3, "tool calling": 3, "context engineering": 4, "chunking": 2,
    "monitoring": 2, "tracing": 2, "rbac": 2, "langsmith": 2, "streaming": 1,
}

BOOST_RE = None


def load_main():
    return MAIN_TEX.read_text(encoding="utf-8")


MARK_SKILLS = "%-----------PROGRAMMING SKILLS-----------"
MARK_EXP = "%-----------EXPERIENCE-----------"
MARK_PROJ = "%-----------PROJECTS-----------"
MARK_EDU = "%-----------EDUCATION-----------"


def split_sections(tex):
    i_sk = tex.index(MARK_SKILLS)
    i_ex = tex.index(MARK_EXP)
    i_pr = tex.index(MARK_PROJ)
    i_ed = tex.index(MARK_EDU)
    return {
        "head": tex[:i_sk],
        "skills": tex[i_sk:i_ex],
        "exp": tex[i_ex:i_pr],
        "proj": tex[i_pr:i_ed],
        "edu": tex[i_ed:],
    }


def build_terms(jd):
    jd_l = (jd or "").lower()
    toks = re.findall(r"[a-z][a-z0-9+#./-]{1,}", jd_l)
    tf = collections.Counter(t for t in toks if t not in STOP and len(t) >= 2)
    weights = {}
    for t, n in tf.items():
        weights[t] = (1.0 + min(n, 6) * 0.5)
    return jd_l, weights


def score_text(jd_l, weights, text):
    tl = text.lower()
    score = 0.0
    # boosted phrases
    for phrase, w in BOOST_PHRASES.items():
        if phrase in jd_l and phrase in tl:
            score += w
    # generic token overlap
    toks = set(re.findall(r"[a-z][a-z0-9+#./-]{1,}", tl))
    for t in toks:
        if t in weights:
            score += weights[t]
    return score


def parse_skills(skills_sec):
    m = re.search(r"(\\small\{\\item\{\n)(.*?)(\n\s*\}\}\n)", skills_sec, re.S)
    if not m:
        raise RuntimeError("cannot parse skills block")
    body = m.group(2)
    lines = [ln.strip() for ln in body.split("\\\\\n")]
    lines = [ln for ln in lines if ln.strip()]
    return m.group(1), lines, m.group(3)


def parse_exp(exp_sec):
    # return (before_list, items, between, after)
    start = exp_sec.index("\\resumeItemListStart")
    end = exp_sec.index("\\resumeItemListEnd")
    head = exp_sec[:start + len("\\resumeItemListStart")]
    tail = exp_sec[end:]
    body = exp_sec[start + len("\\resumeItemListStart"):end]
    items = [ln.strip() for ln in body.splitlines() if ln.strip().startswith("\\resumeItem{")]
    rest = [ln for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("\\resumeItem{")]
    return head, items, rest, tail


def parse_projects(proj_sec):
    idx = proj_sec.index("\\resumeSubHeadingListStart") + len("\\resumeSubHeadingListStart")
    end_idx = proj_sec.rindex("\\resumeSubHeadingListEnd")
    pre = proj_sec[:idx]
    post = proj_sec[end_idx:]
    body = proj_sec[idx:end_idx]
    # split at each \resumeProjectHeading
    parts = re.split(r"(?=\\resumeProjectHeading)", body)
    blocks = []
    for part in parts:
        if not part.strip():
            continue
        blocks.append(part)
    parsed = []
    for b in blocks:
        lines = b.splitlines()
        heading_lines = []
        items = []
        other = []
        for ln in lines:
            s = ln.strip()
            if s.startswith("\\resumeItem{"):
                items.append(s)
            elif s.startswith("\\resumeItemListStart") or s.startswith("\\resumeItemListEnd"):
                other.append(ln)
            elif s == "":
                continue
            else:
                if not items:
                    heading_lines.append(ln)
                else:
                    other.append(ln)
        parsed.append({"heading": "\n".join(heading_lines).rstrip(), "items": items, "other": other})
    return pre, parsed, post


def render_project(block):
    # reconstruct: heading, \resumeItemListStart, items, \resumeItemListEnd
    out = [block["heading"].rstrip()]
    out.append("          \\resumeItemListStart")
    for it in block["items"]:
        out.append("            " + it)
    out.append("          \\resumeItemListEnd")
    return "\n".join(out) + "\n"


def extract_content(tex):
    secs = split_sections(tex)
    _, skills_lines, _ = parse_skills(secs["skills"])
    _, exp_items, _, _ = parse_exp(secs["exp"])
    _, proj_blocks, _ = parse_projects(secs["proj"])
    proj_items = [it for b in proj_blocks for it in b["items"]]
    proj_heads = [re.sub(r"\s+", " ", b["heading"]) for b in proj_blocks]
    return {
        "skills": skills_lines,
        "exp": exp_items,
        "proj_items": proj_items,
        "proj_heads": proj_heads,
    }


def tailor(tex, jd):
    jd_l, weights = build_terms(jd)
    secs = split_sections(tex)
    sk_pre, sk_lines, sk_post = parse_skills(secs["skills"])

    def _skill_rank(line):
        low = line.lower()
        # Languages are the conventional first block (Python/JS appear in every JD);
        # certifications should never outrank hands-on skills just because they mention a model or cloud.
        if "programming languages" in low:
            return 0
        if "certifications" in low:
            return 2
        return 1

    sk_scored = sorted(
        enumerate(sk_lines),
        key=lambda t: (_skill_rank(t[1]), -score_text(jd_l, weights, t[1]), t[0]),
    )
    new_sk_lines = [ln for _, ln in sk_scored]
    new_skills = secs["skills"][:secs["skills"].index(sk_pre)] + sk_pre + " \\\\\n".join(new_sk_lines) + sk_post + secs["skills"][secs["skills"].index(sk_post) + len(sk_post):]

    exp_head, exp_items, exp_rest, exp_tail = parse_exp(secs["exp"])
    exp_scored = sorted(enumerate(exp_items), key=lambda t: (-score_text(jd_l, weights, t[1]), t[0]))
    new_exp_items = [it for _, it in exp_scored]
    new_exp = exp_head + "\n" + "\n".join("        " + it for it in new_exp_items) + "\n      " + exp_tail

    proj_pre, proj_blocks, proj_post = parse_projects(secs["proj"])
    for b in proj_blocks:
        b["_score"] = score_text(jd_l, weights, b["heading"]) + sum(score_text(jd_l, weights, it) for it in b["items"]) * 0.5
        sc = sorted(enumerate(b["items"]), key=lambda t: (-score_text(jd_l, weights, t[1]), t[0]))
        b["items"] = [it for _, it in sc]
    proj_blocks_sorted = sorted(enumerate(proj_blocks), key=lambda t: (-t[1]["_score"], t[0]))
    new_proj = proj_pre + "\n" + "".join(render_project(b) for _, b in proj_blocks_sorted) + proj_post

    new_tex = secs["head"] + new_skills + new_exp + new_proj + secs["edu"]
    meta = {
        "skills_order": [re.match(r"\\textbf\{([^}]*)\}", l).group(1) if re.match(r"\\textbf\{([^}]*)\}", l) else l[:40] for l in new_sk_lines],
        "exp_order": [it[:90] for it in new_exp_items],
        "proj_order": [re.sub(r"\s+", " ", b["heading"]).strip()[:120] for _, b in proj_blocks_sorted],
    }
    return new_tex, meta


def verify(orig_tex, new_tex):
    a = extract_content(orig_tex)
    b = extract_content(new_tex)
    problems = []
    for k in ("skills", "exp", "proj_items", "proj_heads"):
        if collections.Counter(a[k]) != collections.Counter(b[k]):
            problems.append(f"{k}: content mismatch (orig {len(a[k])} vs new {len(b[k])})")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job-json", required=True)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--no-build", action="store_true")
    args = ap.parse_args()
    job = json.load(open(args.job_json, encoding="utf-8"))
    jd = job.get("description_text") or job.get("description") or ""
    orig = load_main()
    new_tex, meta = tailor(orig, jd)
    problems = verify(orig, new_tex)
    if problems:
        print("VERIFY FAILED:", problems, file=sys.stderr)
        sys.exit(2)
    out_dir = Path(args.out_dir or Path(args.job_json).parent).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    header = (
        "% ============================================================\n"
        f"% TAILORED RESUME — job {job.get('id')} | {job.get('company')} | {job.get('role')}\n"
        f"% URL: {job.get('url')}\n"
        f"% Tailored: {job.get('tailored_at') or datetime.date.today().isoformat()} — reordered true content only (no new claims)\n"
        f"% Skills order: {meta['skills_order']}\n"
        f"% Projects order: {meta['proj_order']}\n"
        "% ============================================================\n"
    )
    tex_path = out_dir / "resume.tex"
    tex_path.write_text(header + new_tex, encoding="utf-8")
    out_pdf = out_dir / DEFAULT_RESUME_NAME
    if not args.no_build:
        rel_tex = tex_path.as_posix()
        rel_pdf = out_pdf.as_posix()
        r = subprocess.run([find_bash(), str(SCRIPTS_DIR / "build_resume.sh"), rel_tex, rel_pdf],
                            cwd=str(ROOT),
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)
            sys.exit(3)
        print(r.stdout.strip())
        # verify ATS text extraction
        t = subprocess.run(["pdftotext", "-layout", str(out_pdf), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        txt = t.stdout
        pages = re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(out_pdf)], capture_output=True, text=True).stdout or "")
        info = subprocess.run(["pdfinfo", str(out_pdf)], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        pages = re.search(r"Pages:\s+(\d+)", info)
        meta["pages"] = int(pages.group(1)) if pages else None
        meta["pdf_bytes"] = out_pdf.stat().st_size
        meta["pdftotext_chars"] = len(txt)
        # keyword coverage in PDF
        jd_terms = ["python", "rag", "llm", "agent", "azure", "langchain", "fastapi", "react", "next.js", "typescript", "javascript", "docker", "terraform", "aws", "gcp", "postgresql", "evaluation", "embeddings", "vector", "prompt", "fastapi", "node.js", "sql", "machine learning", "genai", "multi-agent", "mcp", "guardrails", "observability", "kubernetes", "microservices", "api"]
        jd_l = (jd or "").lower()
        covered, missing = [], []
        for term in jd_terms:
            if term in jd_l:
                if term in txt.lower():
                    covered.append(term)
                else:
                    missing.append(term)
        meta["jd_keywords_covered"] = covered
        meta["jd_keywords_not_in_resume"] = missing
        job["resume_tailoring"] = meta
        json.dump(job, open(args.job_json, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        for aux in ("resume.aux", "resume.log", "resume.out", "resume.pass1.log", "resume.pass2.log"):
            try:
                (out_dir / aux).unlink()
            except OSError:
                pass
        print("pages:", meta["pages"], "bytes:", meta["pdf_bytes"], "covered:", covered, "missing:", missing)


if __name__ == "__main__":
    main()
