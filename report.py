"""
report.py
=========
Renders `output/report.html`: a single self-contained page (no server,
no build step) for working through the internship lead list — search,
filter by city/industry/pipeline stage, open a tailored Gmail or mailto
application draft in one click, and track application status + personal
notes in `localStorage`.

Scraped text is untrusted, so every value is rendered via `textContent`
and only `http(s)` links are rendered as anchors; embedded JSON escapes
`</` so a hostile page title cannot break out of the `<script>` tag.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import List
from urllib.parse import urlparse

from company import Company
from config import ScraperConfig
from logger import get_logger

logger = get_logger(__name__)


def _domain_key(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else (host or url)


def _company_payload(c: Company) -> dict:
    return {
        "key": _domain_key(c.website),
        "name": c.name,
        "website": c.website,
        "city": c.city,
        "industry": c.industry,
        "score": c.lead_score,
        "stars": c.internship_score.stars if c.internship_score else 0,
        "reason": c.internship_score.reason if c.internship_score else "",
        "email": c.best_email(),
        "emails": sorted(c.emails),
        "phones": sorted(c.phones),
        "address": c.address,
        "rating": c.rating,
        "reviews": c.reviews,
        "linkedin": c.linkedin,
        "careers": c.careers_url or c.recruitment_url,
        "jobs": c.job_listings[:12],
        "internships": c.internship_listings[:12],
        "tech": sorted(c.technologies),
        "status": c.status,
        "lastSeen": c.last_seen,
    }


def render_report(companies: List[Company]) -> str:
    payload = json.dumps([_company_payload(c) for c in companies], ensure_ascii=False)
    payload = payload.replace("</", "<\\/")
    return (
        _TEMPLATE
        .replace("__DATA__", payload)
        .replace("__GENERATED__", date.today().isoformat())
    )


def export_report(companies: List[Company], cfg: ScraperConfig) -> Path:
    path = Path(cfg.output_dir) / cfg.report_filename
    path.write_text(render_report(companies), encoding="utf-8")
    logger.info("Wrote HTML report: %s (%d companies)", path, len(companies))
    return path


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SCRIPO — Internship Outreach Cockpit</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:ital,wght@0,400;0,700;1,400&family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,700;12..96,800&display=swap" rel="stylesheet">
<style>
  :root {
    --ink: #141829;
    --muted: #555b75;
    --paper: #f6f7fb;
    --surface: #ffffff;
    --subtle: #eef1f8;
    --line: #dfe3ef;
    --majorelle: #3d34c9;
    --majorelle-soft: #ecebff;
    --saffron: #e59a13;
    --saffron-soft: #fff6df;
    --mint: #16794f;
    --mint-soft: #e6f6ee;
    --display: "Bricolage Grotesque", "Segoe UI", system-ui, sans-serif;
    --body: "Atkinson Hyperlegible", "Segoe UI", system-ui, sans-serif;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--paper); color: var(--ink); font: 16px/1.5 var(--body); }
  a { color: var(--majorelle); text-underline-offset: 2px; }
  :focus-visible { outline: 3px solid var(--saffron); outline-offset: 2px; }
  .wrap { max-width: 1200px; margin: 0 auto; padding: 0 24px; }

  header { padding: 44px 0 26px; border-bottom: 1px solid var(--line); background: var(--surface); }
  .brand-row { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 12px; margin-bottom: 10px; }
  .wordmark { font: 800 1.05rem/1 var(--display); color: var(--majorelle); letter-spacing: -0.01em; }
  .stamp { color: var(--muted); font-size: .9rem; }
  h1 { font: 800 clamp(2.1rem, 4.4vw, 3.35rem)/1.05 var(--display); letter-spacing: -0.025em; margin: 0 0 10px; max-width: 22ch; }
  .lede { color: var(--muted); font-size: 1.06rem; margin: 0; max-width: 68ch; }
  .facts { display: flex; flex-wrap: wrap; gap: 14px 36px; margin: 26px 0 0; padding: 0; list-style: none; }
  .facts b { font: 800 1.75rem/1 var(--display); display: block; color: var(--ink); }
  .facts span { color: var(--muted); font-size: .9rem; }

  .stage-bar { background: var(--surface); border-bottom: 1px solid var(--line); padding: 10px 0; }
  .stage-bar .wrap { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .tab { font: 700 .9rem/1 var(--body); padding: 8px 13px; border-radius: 999px; border: 1px solid var(--line);
    background: var(--paper); color: var(--muted); cursor: pointer; display: inline-flex; gap: 6px; align-items: center; }
  .tab[aria-pressed="true"] { background: var(--ink); border-color: var(--ink); color: #fff; }
  .tab b { font-weight: 700; opacity: .85; }
  .export-btn { margin-left: auto; font: 700 .88rem/1 var(--body); padding: 8px 13px; border-radius: 8px;
    border: 1px solid var(--line); background: var(--surface); color: var(--ink); cursor: pointer; }
  .export-btn:hover { border-color: var(--majorelle); color: var(--majorelle); }

  .controls { position: sticky; top: 0; z-index: 10; background: color-mix(in srgb, var(--paper) 93%, transparent);
    backdrop-filter: blur(8px); border-bottom: 1px solid var(--line); padding: 12px 0; }
  .controls .wrap { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .controls input[type=search], .controls select { font: inherit; font-size: .95rem; padding: 8px 12px;
    border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--ink); }
  .controls input[type=search] { flex: 1 1 240px; min-width: 200px; }
  .toggle { display: inline-flex; gap: 6px; align-items: center; font-size: .92rem; color: var(--muted); cursor: pointer; user-select: none; }
  .count { margin-left: auto; color: var(--muted); font-size: .9rem; font-variant-numeric: tabular-nums; }

  ol.leads { list-style: none; margin: 20px auto 64px; padding: 0 24px; max-width: 1200px; }
  .lead { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; margin-bottom: 12px; }
  .lead.dead { opacity: .55; }
  .lead[data-stage="applied"], .lead[data-stage="interview"] { border-left: 4px solid var(--mint); }
  .lead[data-stage="shortlisted"] { border-left: 4px solid var(--saffron); }
  .lead[data-stage="skip"] { opacity: .58; }

  .row { display: grid; grid-template-columns: 68px minmax(0, 2.1fr) minmax(0, 1.65fr) minmax(0, 1.65fr) 142px;
    gap: 16px; align-items: center; padding: 16px 18px; }
  .badge { width: 58px; height: 58px; display: grid; place-items: center; font: 800 1.2rem/1 var(--display); color: #fff;
    /* 8-point Moroccan zellige star */
    clip-path: polygon(50% 0, 63% 19%, 85% 15%, 81% 37%, 100% 50%, 81% 63%, 85% 85%, 63% 81%, 50% 100%, 37% 81%, 15% 85%, 19% 63%, 0 50%, 19% 37%, 15% 15%, 37% 19%);
    background: #8c93ad; font-variant-numeric: tabular-nums; }
  .badge.hot { background: var(--saffron); color: var(--ink); }
  .badge.warm { background: var(--majorelle); }

  .name { font: 700 1.15rem/1.25 var(--display); margin: 0; overflow-wrap: anywhere; }
  .name a { color: inherit; text-decoration: none; }
  .name a:hover { color: var(--majorelle); text-decoration: underline; }
  .where { color: var(--muted); font-size: .9rem; margin: 3px 0 4px; }
  .meta-line { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .stars { color: var(--saffron); letter-spacing: 1px; font-size: .92rem; }
  .pill-rating { font-size: .78rem; padding: 2px 7px; border-radius: 6px; background: var(--saffron-soft); color: #7c5100; font-weight: 700; }

  .contact { display: flex; flex-direction: column; gap: 7px; font-size: .93rem; min-width: 0; }
  .contact .email { font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .actions { display: flex; flex-wrap: wrap; gap: 6px; }
  .btn { font: 700 .82rem/1 var(--body); padding: 7px 10px; border-radius: 7px; border: 1px solid var(--line);
    background: var(--surface); color: var(--ink); cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; }
  .btn:hover { border-color: var(--majorelle); color: var(--majorelle); }
  .btn.primary { background: var(--majorelle); border-color: var(--majorelle); color: #fff; }
  .btn.primary:hover { background: #2f27a8; color: #fff; }
  .phone-link { color: var(--muted); font-size: .88rem; text-decoration: none; }
  .phone-link:hover { color: var(--majorelle); text-decoration: underline; }
  .none { color: var(--muted); font-style: italic; font-size: .88rem; }

  .openings { font-size: .91rem; min-width: 0; }
  .openings strong { color: var(--mint); }
  .openings ul { margin: 4px 0 0; padding-left: 17px; }
  .openings li { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
  .chip { font-size: .75rem; padding: 2px 8px; border-radius: 999px; background: var(--majorelle-soft); color: var(--majorelle); font-weight: 700; }

  .stage-select { width: 100%; font: 700 .86rem/1.2 var(--body); padding: 8px 10px; border-radius: 8px;
    border: 1px solid var(--line); background: var(--subtle); color: var(--ink); cursor: pointer; }
  .stage-select[data-val="applied"], .stage-select[data-val="interview"] { background: var(--mint-soft); color: var(--mint); border-color: #b7e4ce; }
  .stage-select[data-val="shortlisted"] { background: var(--saffron-soft); color: #8a5a00; border-color: #f3d68b; }

  details { border-top: 1px solid var(--subtle); }
  summary { cursor: pointer; padding: 8px 18px; color: var(--muted); font-size: .86rem; user-select: none; }
  summary:hover { color: var(--ink); }
  .more { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 14px 24px; padding: 6px 18px 18px; font-size: .9rem; }
  .more h3 { font: 700 .92rem/1.2 var(--display); margin: 0 0 5px; color: var(--ink); }
  .more p { margin: 0; overflow-wrap: anywhere; color: var(--muted); }
  .more .links-row { display: flex; flex-wrap: wrap; gap: 10px; }
  .note-box { width: 100%; font: inherit; font-size: .88rem; padding: 7px 10px; border: 1px solid var(--line);
    border-radius: 8px; resize: vertical; min-height: 54px; background: var(--paper); color: var(--ink); }

  .empty { text-align: center; padding: 60px 24px; color: var(--muted); background: var(--surface);
    border: 1px dashed var(--line); border-radius: 14px; }
  footer { color: var(--muted); font-size: .85rem; padding: 0 0 44px; }

  @media (max-width: 980px) {
    .row { grid-template-columns: 56px minmax(0, 1fr); gap: 12px; }
    .contact, .openings, .tracker-col { grid-column: 2; }
    .badge { width: 50px; height: 50px; font-size: 1.05rem; }
  }
  @media (prefers-reduced-motion: no-preference) { details[open] .more { animation: reveal .16s ease-out; } }
  @keyframes reveal { from { opacity: 0; transform: translateY(-3px); } }
</style>
</head>
<body>
<header>
  <div class="wrap">
    <div class="brand-row">
      <span class="wordmark">SCRIPO</span>
      <span class="stamp">Updated __GENERATED__</span>
    </div>
    <h1 id="headline">Internship leads</h1>
    <p class="lede" id="lede"></p>
    <ul class="facts" id="facts"></ul>
  </div>
</header>

<div class="stage-bar" role="toolbar" aria-label="Application pipeline filter">
  <div class="wrap" id="stageTabs">
    <button type="button" class="export-btn" id="exportCrm">Download tracker CSV</button>
  </div>
</div>

<div class="controls" role="search">
  <div class="wrap">
    <input type="search" id="q" placeholder="Search company, stack (python, react, docker), role, or note..." aria-label="Search leads">
    <select id="city" aria-label="Filter by city"><option value="">All cities</option></select>
    <select id="industry" aria-label="Filter by industry"><option value="">All industries</option></select>
    <select id="sort" aria-label="Sort leads">
      <option value="score">Highest lead score</option>
      <option value="openings">Most open roles</option>
      <option value="rating">Highest Google rating</option>
      <option value="name">Company A to Z</option>
    </select>
    <label class="toggle"><input type="checkbox" id="hasEmail"> Direct email</label>
    <label class="toggle"><input type="checkbox" id="hasIntern"> Internship listed</label>
    <span class="count" id="count" aria-live="polite"></span>
  </div>
</div>

<ol class="leads" id="leads"></ol>
<footer class="wrap">Collected from public company websites and Google Maps listings. Pipeline statuses and notes stay in your browser's local storage.</footer>

<script type="application/json" id="data">__DATA__</script>
<script>
(() => {
  const STORAGE_KEY = "scripo.crm.v1";
  const STAGES = [
    ["all", "All leads"],
    ["todo", "To contact"],
    ["shortlisted", "Shortlisted"],
    ["applied", "Applied"],
    ["interview", "Interview"],
    ["skip", "Skipped"],
  ];
  const STAGE_OPTIONS = STAGES.slice(1);

  const data = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : "");

  let crm = {};
  try { crm = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}") || {}; } catch { crm = {}; }
  const saveCrm = () => { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(crm)); } catch {} };
  const getStage = (c) => (crm[c.key] && crm[c.key].stage) || "todo";
  const getNote = (c) => (crm[c.key] && crm[c.key].note) || "";
  const setEntry = (c, patch) => {
    crm[c.key] = { stage: getStage(c), note: getNote(c), updatedAt: new Date().toISOString().slice(0, 10), ...patch };
    saveCrm();
  };

  let activeStage = "all";

  const el = (tag, props = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else n.setAttribute(k, v);
    }
    for (const k of kids) if (k) n.append(k);
    return n;
  };
  const link = (href, text, cls) => {
    const url = safeUrl(href);
    return url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text, ...(cls ? { class: cls } : {}) }) : null;
  };

  const withEmail = data.filter((c) => c.email).length;
  const withInterns = data.filter((c) => c.internships.length).length;
  const withJobs = data.filter((c) => c.jobs.length).length;
  $("headline").textContent = data.length ? `${data.length} Moroccan tech companies ready to review` : "No companies discovered yet";
  $("lede").textContent = data.length
    ? `${withInterns} have active internship postings and ${withEmail} have a verified direct email. Work from top to bottom, open a pre-filled draft in Gmail, and mark each lead as you go.`
    : "Run python app.py --max-queries 10 to populate your lead list.";

  for (const [n, label] of [
    [withInterns, "with internship offers"],
    [withJobs, "with open positions"],
    [withEmail, "with direct email"],
    [data.filter((c) => c.phones.length).length, "with phone number"],
  ]) {
    $("facts").append(el("li", {}, el("b", { text: String(n) }), el("span", { text: label })));
  }

  const fill = (select, values) => [...new Set(values.filter(Boolean))].sort().forEach((v) => select.append(el("option", { value: v, text: v })));
  fill($("city"), data.map((c) => c.city));
  fill($("industry"), data.map((c) => c.industry));

  const buildDraft = (c) => {
    const offer = c.internships[0] || "";
    const stack = c.tech.slice(0, 4).join(", ");
    const subject = offer
      ? `Candidature - ${offer} - ${c.name}`
      : `Candidature spontanée - Stage PFE / PFA - ${c.name}`;
    const intro = offer
      ? `Suite à votre offre « ${offer} », je souhaite vous proposer ma candidature pour un stage au sein de ${c.name}.`
      : `Étudiant en ingénierie informatique et réseaux, je souhaite vous proposer ma candidature pour un stage (PFE / PFA) au sein de ${c.name}.`;
    const techLine = stack
      ? `\nVos projets autour de ${stack} correspondent directement aux technologies sur lesquelles je travaille.`
      : "";
    const body = `Bonjour,\n\n${intro}${techLine}\n\nVous trouverez mon CV en pièce jointe. Je serais ravi d'échanger lors d'un court entretien à votre convenance.\n\nCordialement,\nAkram Baticha`;
    return { subject, body };
  };

  const gmailUrl = (c) => {
    const { subject, body } = buildDraft(c);
    return `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(c.email)}&su=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  };
  const mailtoUrl = (c) => {
    const { subject, body } = buildDraft(c);
    return `mailto:${encodeURIComponent(c.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  };

  const renderTabs = () => {
    const bar = $("stageTabs");
    const exportBtn = $("exportCrm");
    const counts = { all: data.length, todo: 0, shortlisted: 0, applied: 0, interview: 0, skip: 0 };
    for (const c of data) counts[getStage(c)] = (counts[getStage(c)] || 0) + 1;
    const tabs = STAGES.map(([key, label]) => {
      const btn = el("button", {
        type: "button",
        class: "tab",
        "aria-pressed": String(activeStage === key),
      }, el("span", { text: label }), el("b", { text: String(counts[key] || 0) }));
      btn.addEventListener("click", () => { activeStage = key; renderTabs(); render(); });
      return btn;
    });
    bar.replaceChildren(...tabs, exportBtn);
  };

  const card = (c) => {
    const stage = getStage(c);
    const tier = c.score >= 60 ? "hot" : c.score >= 30 ? "warm" : "";
    const badge = el("div", { class: `badge ${tier}`, role: "img", "aria-label": `Lead score ${c.score} out of 100`, text: String(c.score) });

    const where = [c.city, c.industry].filter(Boolean).join(" — ");
    const metaLine = el("div", { class: "meta-line" },
      el("span", { class: "stars", title: `Internship probability ${c.stars}/5`, text: "★".repeat(c.stars) + "☆".repeat(5 - c.stars) }));
    if (c.rating != null) {
      metaLine.append(el("span", { class: "pill-rating", text: `${c.rating} ★ (${c.reviews})` }));
    }
    const ident = el("div", {},
      el("p", { class: "name" }, link(c.website, c.name) || el("span", { text: c.name })),
      el("p", { class: "where", text: where }),
      metaLine);

    const contact = el("div", { class: "contact" });
    if (c.email) {
      contact.append(el("span", { class: "email", title: c.email, text: c.email }));
      const copy = el("button", { class: "btn", type: "button", text: "Copy" });
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(c.email); copy.textContent = "Copied"; }
        catch { copy.textContent = "Failed"; }
        setTimeout(() => (copy.textContent = "Copy"), 1400);
      });
      const gmail = link(gmailUrl(c), "Gmail draft", "btn primary");
      const mail = el("a", { class: "btn", href: mailtoUrl(c), text: "Mail app" });
      contact.append(el("div", { class: "actions" }, gmail, mail, copy));
    } else {
      contact.append(el("span", { class: "none", text: "No direct email on site" }));
    }
    if (c.phones.length) {
      contact.append(el("a", { class: "phone-link", href: `tel:${c.phones[0].replace(/[^\d+]/g, "")}`, text: c.phones[0] }));
    }

    const openings = el("div", { class: "openings" });
    if (c.jobs.length) {
      openings.append(
        el("strong", { text: `${c.jobs.length} open role${c.jobs.length > 1 ? "s" : ""}` }),
        el("span", { text: c.internships.length ? ` (${c.internships.length} internship)` : "" }),
      );
      const ul = el("ul");
      for (const t of (c.internships.length ? c.internships : c.jobs).slice(0, 3)) {
        ul.append(el("li", { title: t, text: t }));
      }
      openings.append(ul);
    } else if (c.careers) {
      openings.append(link(c.careers, "Careers page available"));
    } else {
      openings.append(el("span", { class: "none", text: "No public openings listed" }));
    }
    if (c.tech.length) {
      const chips = el("div", { class: "chips" });
      for (const t of c.tech.slice(0, 7)) chips.append(el("span", { class: "chip", text: t }));
      openings.append(chips);
    }

    const li = el("li", { class: `lead${c.status === "dead" ? " dead" : ""}`, "data-stage": stage });
    const stageSelect = el("select", { class: "stage-select", "aria-label": `Pipeline status for ${c.name}`, "data-val": stage });
    for (const [val, label] of STAGE_OPTIONS) {
      const opt = el("option", { value: val, text: label });
      if (val === stage) opt.selected = true;
      stageSelect.append(opt);
    }
    stageSelect.addEventListener("change", () => {
      setEntry(c, { stage: stageSelect.value });
      stageSelect.setAttribute("data-val", stageSelect.value);
      li.setAttribute("data-stage", stageSelect.value);
      renderTabs();
      if (activeStage !== "all") render();
    });
    const trackerCol = el("div", { class: "tracker-col" }, stageSelect);

    const more = el("div", { class: "more" });
    const block = (title, ...content) => more.append(el("div", {}, el("h3", { text: title }), ...content));
    block("Scoring breakdown", el("p", { text: c.reason || "Scored from contact reachability and hiring signals." }));
    if (c.emails.length > 1) block("All emails found", el("p", { text: c.emails.join(", ") }));
    if (c.phones.length > 1) block("All phones", el("p", { text: c.phones.join(", ") }));
    if (c.address) block("Address", el("p", { text: c.address }));

    const linksRow = el("div", { class: "links-row" });
    for (const [href, label] of [[c.website, "Website"], [c.careers, "Careers page"], [c.linkedin, "LinkedIn"]]) {
      const a = link(href, label);
      if (a) linksRow.append(a);
    }
    if (!c.linkedin) {
      const q = encodeURIComponent(`${c.name} ${c.city} site:linkedin.com/company`);
      linksRow.append(link(`https://www.google.com/search?q=${q}`, "Search LinkedIn"));
    }
    block("Links", linksRow);
    if (c.jobs.length > 3) block("All detected roles", el("p", { text: c.jobs.join(" • ") }));

    const noteInput = el("textarea", {
      class: "note-box",
      placeholder: "Add private note (contact name, date applied, follow-up date)...",
      "aria-label": `Personal note for ${c.name}`,
    });
    noteInput.value = getNote(c);
    noteInput.addEventListener("change", () => setEntry(c, { note: noteInput.value.trim() }));
    block("Your notes", noteInput);

    const notePreview = getNote(c) ? " (has note)" : "";
    li.append(
      el("div", { class: "row" }, badge, ident, contact, openings, trackerCol),
      el("details", {}, el("summary", { text: `Details & notes${notePreview}` }), more),
    );
    return li;
  };

  const render = () => {
    const q = $("q").value.trim().toLowerCase();
    const city = $("city").value, industry = $("industry").value;
    const needEmail = $("hasEmail").checked, needIntern = $("hasIntern").checked;
    const rows = data.filter((c) => {
      const stage = getStage(c);
      if (activeStage !== "all" && stage !== activeStage) return false;
      if (city && c.city !== city) return false;
      if (industry && c.industry !== industry) return false;
      if (needEmail && !c.email) return false;
      if (needIntern && !c.internships.length) return false;
      if (q) {
        const hay = [c.name, c.website, c.city, c.industry, getNote(c), ...c.tech, ...c.jobs].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const sorters = {
      score: (a, b) => b.score - a.score || b.stars - a.stars,
      openings: (a, b) => b.internships.length - a.internships.length || b.jobs.length - a.jobs.length || b.score - a.score,
      rating: (a, b) => (b.rating || 0) - (a.rating || 0) || b.reviews - a.reviews || b.score - a.score,
      name: (a, b) => a.name.localeCompare(b.name),
    };
    rows.sort(sorters[$("sort").value]);
    const list = $("leads");
    list.replaceChildren(...rows.map(card));
    if (!rows.length) {
      list.append(el("li", {
        class: "empty",
        text: data.length
          ? "No companies match the active filters. Reset search or switch pipeline stage above."
          : "No leads yet — run python app.py --max-queries 10 to start discovering companies.",
      }));
    }
    $("count").textContent = `${rows.length} of ${data.length} shown`;
  };

  $("exportCrm").addEventListener("click", () => {
    const cols = ["Pipeline Stage", "Personal Note", "Lead Score", "Company", "City", "Industry", "Email", "Phone", "Website", "Careers", "Internship Listings", "Technologies"];
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [cols.map(esc).join(",")];
    for (const c of data) {
      lines.push([
        getStage(c), getNote(c), c.score, c.name, c.city, c.industry,
        c.email, c.phones.join("; "), c.website, c.careers,
        c.internships.join("; "), c.tech.join("; "),
      ].map(esc).join(","));
    }
    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `scripo-tracker-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  });

  for (const id of ["q", "city", "industry", "sort", "hasEmail", "hasIntern"]) {
    $(id).addEventListener("input", render);
  }
  renderTabs();
  render();
})();
</script>
</body>
</html>
"""
