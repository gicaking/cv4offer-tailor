"""Core CV tailoring engine — matches master CV content to a job posting using AI."""

import json
import re
import subprocess
from pathlib import Path

from anthropic import Anthropic

from .parser import get_bullet_variants, get_skill_groups, parse_master

SYSTEM_PROMPT = """\
You are a CV optimization expert. Your job is to select the best content from a master CV \
to match a specific job posting.

You will receive:
1. A job posting (text)
2. Available skills pool (grouped)
3. Available bullet variants per company
4. Available summary templates
5. Available achievement variants

Your task: select the optimal combination that maximizes ATS keyword coverage \
while keeping the CV authentic (never copy phrases from the job posting verbatim).

RULES:
- Select 12-18 skills from the pool, distributed across all 4 groups
- For each company, select the best bullet variant (v1/v2/v3) and how many to include
- Write a new summary (3-5 sentences) with metrics. End with career development direction
- Select the best achievement variant (A, B, or C based on industry fit)
- Active voice always. Metrics over adjectives
- Never copy job posting phrases. Rephrase with concrete evidence

Respond ONLY with valid JSON matching the schema below.
"""

SELECTION_SCHEMA = {
    "type": "object",
    "properties": {
        "analysis": {
            "type": "object",
            "properties": {
                "company_name": {"type": "string"},
                "position_title": {"type": "string"},
                "language": {"type": "string", "enum": ["PL", "EN"]},
                "industry": {"type": "string"},
                "ats_keywords": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["company_name", "position_title", "language", "industry", "ats_keywords"],
        },
        "selected_skills": {
            "type": "array",
            "items": {"type": "string"},
            "description": "List of skill IDs to include (12-18 items)",
        },
        "selected_bullets": {
            "type": "object",
            "description": "Map of company name to list of {bullet_num, version} selections",
            "additionalProperties": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "num": {"type": "string"},
                        "version": {"type": "string"},
                    },
                },
            },
        },
        "selected_achievement": {
            "type": "string",
            "description": "Achievement variant ID (e.g. A_bom, B_ml, C_leadtime)",
        },
        "summary_text": {
            "type": "string",
            "description": "New summary text (LaTeX formatted, 3-5 sentences)",
        },
        "header_title": {
            "type": "string",
            "description": "Position title for the CV header",
        },
        "rodo_company": {
            "type": "string",
            "description": "Company name for the RODO clause",
        },
        "ats_coverage": {
            "type": "object",
            "description": "Map of ATS keyword to where it appears in the CV",
            "additionalProperties": {"type": "string"},
        },
    },
    "required": [
        "analysis", "selected_skills", "selected_bullets",
        "selected_achievement", "summary_text", "header_title",
        "rodo_company", "ats_coverage",
    ],
}


def build_selection_prompt(posting: str, parsed: dict) -> str:
    """Build the prompt for AI content selection."""
    skill_groups = get_skill_groups(parsed)
    companies = set()
    for tag_id in parsed["bullets"]:
        company = tag_id.rsplit("_", 2)[0] if "_" in tag_id else tag_id
        # Extract company name (everything before the first number segment)
        m = re.match(r"^([a-zA-Z]+)_", tag_id)
        if m:
            companies.add(m.group(1))

    parts = [
        "## JOB POSTING\n",
        posting,
        "\n\n## AVAILABLE SKILLS\n",
    ]

    for group_name, skills in skill_groups.items():
        parts.append(f"\n### {group_name}\n")
        for skill_id, content in skills:
            parts.append(f"  {skill_id}: {content}")

    parts.append("\n\n## AVAILABLE BULLETS (per company)\n")
    for company in sorted(companies):
        variants = get_bullet_variants(parsed, company)
        if variants:
            parts.append(f"\n### {company}\n")
            for num, versions in sorted(variants.items()):
                for ver, content in sorted(versions.items()):
                    parts.append(f"  {company}_{num}_{ver}: {content}")

    parts.append("\n\n## AVAILABLE ACHIEVEMENTS (#3 variants)\n")
    for ach_id, content in parsed["achievements"].items():
        parts.append(f"  {ach_id}: {content}")

    parts.append("\n\n## AVAILABLE SUMMARY TEMPLATES\n")
    for sum_id, content in parsed["summaries"].items():
        parts.append(f"  {sum_id}: {content}")

    return "\n".join(parts)


def select_content(posting: str, parsed: dict, api_key: str | None = None) -> dict:
    """Use Claude to select optimal CV content for the job posting.

    Args:
        posting: Job posting text.
        parsed: Output of parse_master().
        api_key: Anthropic API key (or set ANTHROPIC_API_KEY env var).

    Returns:
        Selection dict matching SELECTION_SCHEMA.
    """
    client = Anthropic(api_key=api_key)
    prompt = build_selection_prompt(posting, parsed)

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4096,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )

    text = response.content[0].text
    # Extract JSON from response (handle markdown code blocks)
    json_match = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
    if json_match:
        text = json_match.group(1)

    return json.loads(text)


def assemble_tex(parsed: dict, selection: dict) -> str:
    """Assemble the final .tex file from master CV and AI selection.

    Takes the raw master .tex and substitutes selected content.
    """
    tex = parsed["raw"]

    # Replace header title
    tex = re.sub(
        r"(\\fancyhead\[R\]\{\\textcolor\{darkgray\}\{)[^}]+(})",
        rf'\g<1>{selection["header_title"]}\g<2>',
        tex,
    )

    # Replace RODO company name
    if "rodo_company" in selection:
        tex = re.sub(
            r"%%RODO_COMPANY_NAME",
            selection["rodo_company"],
            tex,
        )

    return tex


def compile_tex(tex_path: str | Path, output_dir: str | Path | None = None) -> Path:
    """Compile .tex to PDF with pdflatex (2 passes).

    Returns path to the generated PDF.
    """
    tex_path = Path(tex_path)
    out_dir = Path(output_dir) if output_dir else tex_path.parent

    for _ in range(2):
        subprocess.run(
            [
                "pdflatex",
                "-interaction=nonstopmode",
                f"-output-directory={out_dir}",
                str(tex_path),
            ],
            capture_output=True,
            check=False,
        )

    return out_dir / tex_path.with_suffix(".pdf").name
