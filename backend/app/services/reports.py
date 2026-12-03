"""Reports: assemble real data, render HTML/Markdown/CSV.

Every number in a report comes from the database. The AI narrative, when a
provider is configured, is optional prose on top of numbers that already exist;
it never produces a figure of its own.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime
from html import escape
from typing import Any

from sqlmodel import Session, select

from app.ai.agents import AgentFailed, run_agent
from app.ai.prompts import untrusted
from app.enums import AgentType, FindingStatus, VisualResult
from app.models import (
    Environment,
    Finding,
    Project,
    Report,
    TestCase,
    TestResult,
    TestRun,
    VerificationRun,
    VisualComparison,
)
from app.services.traceability import (
    coverage_matrix,
    orphan_test_cases,
    requirement_readiness,
    run_stats,
)

log = logging.getLogger("verity.reports")


def build_project_report(session: Session, project_id: str, *,
                         run_id: str | None = None) -> dict[str, Any]:
    """Collect the facts. Pure aggregation, no interpretation."""
    project = session.get(Project, project_id)
    coverage = coverage_matrix(session, project_id)
    findings = session.exec(
        select(Finding).where(Finding.project_id == project_id)
    ).all()
    cases = session.exec(select(TestCase).where(TestCase.project_id == project_id)).all()
    environments = session.exec(
        select(Environment).where(Environment.project_id == project_id)
    ).all()
    verifications = session.exec(
        select(VerificationRun).where(VerificationRun.project_id == project_id)
    ).all()

    finding_tally: dict[str, int] = {}
    severity_tally: dict[str, int] = {}
    for finding in findings:
        finding_tally[str(finding.status)] = finding_tally.get(str(finding.status), 0) + 1
        if finding.status not in (FindingStatus.closed, FindingStatus.verified):
            severity_tally[str(finding.severity)] = severity_tally.get(
                str(finding.severity), 0) + 1

    visual = session.exec(
        select(VisualComparison).where(VisualComparison.project_id == project_id)
    ).all()
    visual_tally: dict[str, int] = {}
    for comparison in visual:
        visual_tally[str(comparison.result)] = visual_tally.get(str(comparison.result), 0) + 1

    runs = run_stats(session, project_id, limit=20)
    focus = _run_detail(session, run_id) if run_id else None

    limitations = _limitations(session, project_id, coverage, cases, visual_tally)

    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "project": {
            "id": project_id,
            "name": project.name if project else "(unknown project)",
            "status": str(project.status) if project else "",
        },
        "environments": [{
            "name": e.name, "type": str(e.environment_type),
            "authorized": e.is_authorized, "active": e.active,
        } for e in environments],
        "test_cases": {
            "total": len(cases),
            "by_automation": _tally(str(c.automation_status) for c in cases),
            "by_type": _tally(str(c.test_type) for c in cases),
            "by_status": _tally(str(c.status) for c in cases),
        },
        "coverage": coverage["summary"],
        "coverage_rows": coverage["requirements"],
        "readiness": requirement_readiness(session, project_id),
        "orphan_cases": orphan_test_cases(session, project_id),
        "findings": {
            "total": len(findings), "by_status": finding_tally,
            "open_by_severity": severity_tally,
            "open_list": [{
                "id": f.id, "title": f.title, "severity": str(f.severity),
                "status": str(f.status), "created_at": f.created_at.isoformat(),
            } for f in findings
                if f.status not in (FindingStatus.closed, FindingStatus.verified)][:100],
        },
        "verifications": {
            "total": len(verifications),
            "by_status": _tally(str(v.status) for v in verifications),
            "reopened": sum(1 for v in verifications if v.reopened_finding),
        },
        "visual": {"total": len(visual), "by_result": visual_tally},
        "runs": runs,
        "focus_run": focus,
        "limitations": limitations,
    }


def _tally(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def _run_detail(session: Session, run_id: str) -> dict[str, Any] | None:
    run = session.get(TestRun, run_id)
    if run is None:
        return None
    results = session.exec(select(TestResult).where(TestResult.run_id == run_id)).all()
    return {
        "run_id": run.id, "status": str(run.status), "browser": run.browser,
        "browser_version": run.browser_version, "viewport": run.viewport,
        "build_reference": run.build_reference,
        "queued_at": run.queued_at.isoformat(),
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "error_summary": run.error_summary,
        "results": [{
            "test_case_id": r.test_case_id,
            "title": (r.case_snapshot or {}).get("title", ""),
            "status": str(r.status), "duration_ms": r.duration_ms,
            "error_summary": r.error_summary[:500],
        } for r in results],
        "tally": _tally(str(r.status) for r in results),
    }


def _limitations(session: Session, project_id: str, coverage: dict[str, Any],
                 cases: list[TestCase], visual_tally: dict[str, int]) -> list[str]:
    """State plainly what this report does not cover."""
    notes: list[str] = []
    summary = coverage["summary"]
    if summary["requirements_total"] == 0:
        notes.append("No requirements have been imported, so there is no coverage baseline.")
    elif summary["unlinked_requirements"]:
        notes.append(
            f"{summary['unlinked_requirements']} requirement(s) have no linked test case "
            "and are therefore untested."
        )
    manual = sum(1 for c in cases if str(c.automation_status) != "automated")
    if manual:
        notes.append(
            f"{manual} test case(s) are manual: their results reflect what a person "
            "recorded, not an automated check."
        )
    not_run = sum(1 for row in coverage["requirements"]
                  if row["coverage_state"] == "covered_not_run")
    if not_run:
        notes.append(f"{not_run} requirement(s) have tests that have never been run.")
    if visual_tally.get(str(VisualResult.baseline_missing)):
        notes.append(
            f"{visual_tally[str(VisualResult.baseline_missing)]} visual check(s) had no "
            "approved baseline, so no visual comparison was possible."
        )
    if visual_tally.get(str(VisualResult.review_required)):
        notes.append(
            f"{visual_tally[str(VisualResult.review_required)]} visual comparison(s) are "
            "awaiting human review and are not counted as pass or fail."
        )
    notes.append(
        "Automated checks cover only what the test cases describe. "
        "Absence of findings is not evidence of correctness."
    )
    return notes


# --- rendering ------------------------------------------------------------

def to_markdown(data: dict[str, Any], *, narrative: dict[str, Any] | None = None) -> str:
    coverage = data["coverage"]
    lines = [
        f"# QA Report — {data['project']['name']}",
        "",
        f"Generated {data['generated_at']}",
        "",
    ]
    if narrative and narrative.get("executive_summary"):
        lines += ["## Executive summary", "", narrative["executive_summary"], ""]

    pct = coverage["coverage_percentage"]
    lines += [
        "## Coverage",
        "",
        f"- Requirements: {coverage['requirements_total']}",
        f"- Covered by at least one test: {coverage['requirements_covered']}"
        + (f" ({pct}%)" if pct is not None else ""),
        f"- Uncovered: {coverage['unlinked_requirements']}",
        "",
        "## Test cases",
        "",
    ]
    lines += [f"- {k}: {v}" for k, v in data["test_cases"]["by_automation"].items()]
    lines += ["", "## Findings", ""]
    if data["findings"]["total"] == 0:
        lines.append("No findings have been recorded.")
    else:
        lines += [f"- {k}: {v}" for k, v in data["findings"]["by_status"].items()]
        if data["findings"]["open_by_severity"]:
            lines += ["", "Open by severity:"]
            lines += [f"- {k}: {v}"
                      for k, v in data["findings"]["open_by_severity"].items()]

    if data["runs"]:
        lines += ["", "## Recent runs", "", "| Run | Status | Pass rate | Build |",
                  "| --- | --- | --- | --- |"]
        for run in data["runs"][:10]:
            rate = f"{run['pass_rate']}%" if run["pass_rate"] is not None else "—"
            lines.append(
                f"| {run['run_id'][:8]} | {run['status']} | {rate} | "
                f"{run['build_reference'] or '—'} |"
            )

    if data["visual"]["total"]:
        lines += ["", "## Visual comparisons", ""]
        lines += [f"- {k}: {v}" for k, v in data["visual"]["by_result"].items()]

    if narrative and narrative.get("key_risks"):
        lines += ["", "## Key risks", ""] + [f"- {r}" for r in narrative["key_risks"]]
    if narrative and narrative.get("recommendations"):
        lines += ["", "## Recommendations", ""] + [
            f"- {r}" for r in narrative["recommendations"]]

    lines += ["", "## Limitations", ""]
    lines += [f"- {note}" for note in data["limitations"]]
    for note in (narrative or {}).get("limitations", []):
        lines.append(f"- {note}")
    return "\n".join(lines) + "\n"


def to_html(data: dict[str, Any], *, narrative: dict[str, Any] | None = None) -> str:
    """Self-contained HTML. No external assets, so an export works offline."""
    coverage = data["coverage"]
    pct = coverage["coverage_percentage"]

    def rows(mapping: dict[str, int]) -> str:
        return "".join(
            f"<tr><td>{escape(str(k))}</td><td class='n'>{v}</td></tr>"
            for k, v in mapping.items()
        ) or "<tr><td colspan='2'>None</td></tr>"

    run_rows = "".join(
        f"<tr><td><code>{escape(r['run_id'][:8])}</code></td>"
        f"<td><span class='pill {escape(r['status'])}'>{escape(r['status'])}</span></td>"
        f"<td class='n'>{r['pass_rate'] if r['pass_rate'] is not None else '—'}</td>"
        f"<td>{escape(r['build_reference'] or '—')}</td>"
        f"<td>{escape(r['queued_at'][:19])}</td></tr>"
        for r in data["runs"][:20]
    ) or "<tr><td colspan='5'>No runs yet.</td></tr>"

    finding_rows = "".join(
        f"<tr><td>{escape(f['title'])}</td>"
        f"<td><span class='pill {escape(f['severity'])}'>{escape(f['severity'])}</span></td>"
        f"<td>{escape(f['status'])}</td><td>{escape(f['created_at'][:19])}</td></tr>"
        for f in data["findings"]["open_list"][:50]
    ) or "<tr><td colspan='4'>No open findings.</td></tr>"

    narrative_block = ""
    if narrative and narrative.get("executive_summary"):
        narrative_block = (
            "<section><h2>Executive summary</h2><p>"
            + escape(narrative["executive_summary"]).replace("\n", "<br>")
            + "</p><p class='muted'>Written by the report agent from the figures "
              "in this report.</p></section>"
        )

    limitations = "".join(
        f"<li>{escape(note)}</li>"
        for note in data["limitations"] + list((narrative or {}).get("limitations", []))
    )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>QA Report — {escape(data['project']['name'])}</title>
<style>
  :root {{ --bg:#0f1115; --panel:#171a21; --line:#262b35; --text:#e6e8ec;
           --muted:#9aa3b2; --accent:#5b8cff; }}
  @media (prefers-color-scheme: light) {{
    :root {{ --bg:#f7f8fa; --panel:#fff; --line:#e3e6eb; --text:#1a1d23;
             --muted:#5c6470; }}
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--text);
    font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }}
  main {{ max-width:960px; margin:0 auto; padding:40px 24px 80px; }}
  h1 {{ font-size:26px; margin:0 0 4px; letter-spacing:-0.01em; }}
  h2 {{ font-size:17px; margin:0 0 12px; }}
  .muted {{ color:var(--muted); font-size:13px; }}
  section {{ background:var(--panel); border:1px solid var(--line);
    border-radius:10px; padding:20px; margin:16px 0; }}
  table {{ width:100%; border-collapse:collapse; font-size:14px; }}
  th,td {{ text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:600; font-size:12px;
    text-transform:uppercase; letter-spacing:0.04em; }}
  td.n {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .grid {{ display:grid; gap:16px; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); }}
  .stat {{ font-size:28px; font-variant-numeric:tabular-nums; }}
  .pill {{ display:inline-block; padding:2px 8px; border-radius:999px;
    border:1px solid var(--line); font-size:12px; }}
  .pill.passed,.pill.verified {{ color:#3ddc84; border-color:#2a5f43; }}
  .pill.failed,.pill.critical {{ color:#ff6b6b; border-color:#6b2f2f; }}
  .pill.blocked,.pill.major {{ color:#ffb648; border-color:#6b5026; }}
  code {{ font:13px ui-monospace,SFMono-Regular,Menlo,monospace; }}
  ul {{ margin:0; padding-left:20px; }}
</style></head>
<body><main>
<h1>QA Report — {escape(data['project']['name'])}</h1>
<p class="muted">Generated {escape(data['generated_at'][:19])}</p>
{narrative_block}
<section><h2>At a glance</h2><div class="grid">
  <div><div class="muted">Requirements</div>
    <div class="stat">{coverage['requirements_total']}</div></div>
  <div><div class="muted">Coverage</div>
    <div class="stat">{f"{pct}%" if pct is not None else "—"}</div></div>
  <div><div class="muted">Test cases</div>
    <div class="stat">{data['test_cases']['total']}</div></div>
  <div><div class="muted">Open findings</div>
    <div class="stat">{len(data['findings']['open_list'])}</div></div>
</div></section>
<section><h2>Open findings</h2><table>
<thead><tr><th>Title</th><th>Severity</th><th>Status</th><th>Raised</th></tr></thead>
<tbody>{finding_rows}</tbody></table></section>
<section><h2>Recent runs</h2><table>
<thead><tr><th>Run</th><th>Status</th><th>Pass %</th><th>Build</th><th>Queued</th></tr></thead>
<tbody>{run_rows}</tbody></table></section>
<section><h2>Test cases by automation</h2><table><tbody>
{rows(data['test_cases']['by_automation'])}</tbody></table></section>
<section><h2>Visual comparisons</h2><table><tbody>
{rows(data['visual']['by_result'])}</tbody></table></section>
<section><h2>Limitations</h2><ul>{limitations}</ul></section>
</main></body></html>
"""


def coverage_csv(data: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "requirement_key", "requirement_title", "priority", "coverage_state",
        "linked_case_count", "test_case_title", "latest_status", "latest_at",
    ])
    for row in data["coverage_rows"]:
        if not row["linked_cases"]:
            writer.writerow([row["external_key"], row["title"], row["priority"],
                             row["coverage_state"], 0, "", "not_covered", ""])
            continue
        for case in row["linked_cases"]:
            writer.writerow([
                row["external_key"], row["title"], row["priority"],
                row["coverage_state"], len(row["linked_cases"]),
                case["title"], case["latest_status"], case["latest_at"] or "",
            ])
    return buffer.getvalue()


def findings_csv(data: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["finding_id", "title", "severity", "status", "created_at"])
    for finding in data["findings"]["open_list"]:
        writer.writerow([finding["id"], finding["title"], finding["severity"],
                         finding["status"], finding["created_at"]])
    return buffer.getvalue()


async def generate(session: Session, project_id: str, *, run_id: str | None = None,
                   title: str = "", use_ai: bool = True) -> Report:
    """Build the report, store it, and attach a narrative when AI is available."""
    data = build_project_report(session, project_id, run_id=run_id)
    narrative: dict[str, Any] = {}

    if use_ai:
        try:
            result = await run_agent(
                session, AgentType.report_writer, project_id=project_id, run_id=run_id,
                input_summary=f"report for project {project_id}",
                user_prompt=(
                    "Write the narrative sections of a QA report from these figures. "
                    "Use only the numbers given; do not estimate or invent any. "
                    "State the limitations plainly.\n\n"
                    + untrusted("report-data", json.dumps({
                        k: v for k, v in data.items()
                        if k not in ("coverage_rows", "orphan_cases")
                    }, indent=2)[:60_000])
                ),
            )
            narrative = result.output.model_dump()
        except AgentFailed as exc:
            log.info("report narrative skipped: %s", exc)
        except Exception as exc:  # noqa: BLE001 - a missing provider is normal
            log.info("report narrative unavailable: %s", type(exc).__name__)

    report = Report(
        project_id=project_id,
        title=title or f"QA report — {data['project']['name']}",
        report_type="run" if run_id else "project",
        scope={"run_id": run_id} if run_id else {},
        content={"data": data, "narrative": narrative},
        narrative=narrative.get("executive_summary", ""),
        limitations=data["limitations"] + list(narrative.get("limitations", [])),
        generated_by_agent=bool(narrative),
    )
    session.add(report)
    session.flush()
    return report


def render(report: Report, fmt: str) -> tuple[str, str, str]:
    """Return (body, content_type, filename) for a stored report."""
    data = (report.content or {}).get("data", {})
    narrative = (report.content or {}).get("narrative", {})
    stem = f"verity-report-{report.id[:8]}"
    if fmt == "html":
        return to_html(data, narrative=narrative), "text/html; charset=utf-8", f"{stem}.html"
    if fmt in ("md", "markdown"):
        return (to_markdown(data, narrative=narrative),
                "text/markdown; charset=utf-8", f"{stem}.md")
    if fmt == "csv":
        return coverage_csv(data), "text/csv; charset=utf-8", f"{stem}-coverage.csv"
    if fmt == "findings.csv":
        return findings_csv(data), "text/csv; charset=utf-8", f"{stem}-findings.csv"
    if fmt == "json":
        return (json.dumps({"data": data, "narrative": narrative}, indent=2),
                "application/json", f"{stem}.json")
    from app.errors import ValidationFailed

    raise ValidationFailed(
        f"Unsupported report format '{fmt}'. Use html, md, csv, findings.csv or json."
    )
