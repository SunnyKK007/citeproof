"use strict";
// RefSentinel web client. Builds every element with textContent, never innerHTML, so text from
// references, papers or upstream APIs cannot inject markup.

const $ = (id) => document.getElementById(id);

const VERDICT_TEXT = {
  verified: "Verified",
  wrong_metadata: "Wrong details",
  not_found: "Not found",
  retracted: "Retracted",
  needs_review: "Check by hand",
};

const EXAMPLE = [
  "1. Knowler WC, Barrett-Connor E, Fowler SE, et al. Reduction in the incidence of type 2 diabetes with lifestyle intervention or metformin. N Engl J Med. 2002;346(6):393-403.",
  "2. Jumper J, Evans R, Pritzel A, et al. Highly accurate protein structure prediction with AlphaFold. Nature. 2020;596(7873):600-609.",
  "3. Sharma P, Gupta R. Quantum lncRNA oscillators regulate zebrafish circadian insulin release. Cell Metab. 2023;35(4):812-829.",
  "4. Wakefield AJ, Murch SH, Anthony A, et al. Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children. Lancet. 1998;351(9103):637-641.",
].join("\n");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function safeUrl(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch {
    return null;
  }
}

function link(text, url) {
  const href = safeUrl(url);
  return href ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, text) : text;
}

async function postJSON(path, body) {
  const file = body instanceof Blob;  // an uploaded file goes as the raw body
  const resp = await fetch(path, {
    method: "POST",
    headers: { "content-type": file ? "application/octet-stream" : "application/json" },
    body: file ? body : JSON.stringify(body),
  });
  let data = null;
  try { data = await resp.json(); } catch { /* non-JSON error page */ }
  if (!resp.ok) {
    const detail = data && data.detail;
    const msg = typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map((d) => d.msg).join("; ")
      : `HTTP ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

// ---------------------------------------------------------------- tabs

const TABS = ["refs", "claim"];

function selectTab(name, focus = false) {
  for (const t of TABS) {
    const tab = $(`tab-${t}`);
    tab.setAttribute("aria-selected", String(t === name));
    tab.tabIndex = t === name ? 0 : -1;
    $(`panel-${t}`).hidden = t !== name;
    $(`${t}-results`).hidden = t !== name;
  }
  if (focus) $(`tab-${name}`).focus();
}
for (const t of TABS) {
  const tab = $(`tab-${t}`);
  tab.addEventListener("click", () => selectTab(t));
  tab.addEventListener("keydown", (ev) => {  // WAI-ARIA tabs: arrow keys move between tabs
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    selectTab(TABS[(TABS.indexOf(t) + 1) % TABS.length], true);
  });
}

// ---------------------------------------------------------------- references

function matchLine(m) {
  if (!m) return null;
  const bits = [m.authors && m.authors.length ? `${m.authors[0]}${m.authors.length > 1 ? " et al" : ""}` : null,
    m.title, m.journal, m.year].filter(Boolean).map((b) => String(b).replace(/\.$/, "")).join(". ");
  const links = [];
  if (m.doi) links.push(link(`doi:${m.doi}`, `https://doi.org/${m.doi}`));
  if (m.pmid) links.push(link(`PMID ${m.pmid}`, `https://pubmed.ncbi.nlm.nih.gov/${m.pmid}/`));
  const p = el("p", {}, el("strong", {}, "Matched: "), bits);
  for (const l of links) p.append(" ", l);
  return p;
}

function diffTable(diffs) {
  if (!diffs || !diffs.length) return null;
  const body = el("tbody");
  for (const d of diffs) {
    const field = { first_page: "first page", first_author: "first author", doi: "DOI", pmid: "PMID", pmcid: "PMCID" }[d.field] || d.field;
    body.append(el("tr", {}, el("td", {}, field), el("td", {}, d.cited ?? ""), el("td", {}, d.actual ?? "")));
  }
  return el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Field"), el("th", {}, "Cited"), el("th", {}, "Record"))), body);
}

function referenceCard(r, i) {
  const flags = (r.flags || []).map((f) => el("span", { class: "pill flag" }, f.replaceAll("_", " ")));
  const failed = r.sources_failed && r.sources_failed.length
    ? el("p", { class: "status" }, `Could not reach: ${r.sources_failed.join(", ")}. A "not found" may be wrong.`)
    : null;
  return el("article", { class: "card" },
    el("div", {}, el("span", { class: `pill v-${r.verdict}` }, VERDICT_TEXT[r.verdict] || r.verdict), " ",
      el("span", { class: "status" }, `#${i + 1}, confidence ${Math.round(r.confidence * 100)}%`)),
    el("div", { class: "raw" }, r.reference.raw),
    el("p", {}, r.explanation.replace("first_page", "first page").replace("first_author", "first author")),
    matchLine(r.match),
    diffTable(r.diffs),
    flags.length ? el("p", {}, ...flags) : null,
    failed);
}

function summary(results) {
  const counts = {};
  for (const r of results) counts[r.verdict] = (counts[r.verdict] || 0) + 1;
  const box = $("refs-summary");
  box.replaceChildren(el("span", { class: "status" }, `${results.length} references:`));
  for (const v of Object.keys(VERDICT_TEXT)) {
    if (counts[v]) box.append(el("span", { class: `pill v-${v}` }, `${VERDICT_TEXT[v]} ${counts[v]}`));
  }
  box.hidden = false;
}

$("refs-example").addEventListener("click", () => { $("refs-text").value = EXAMPLE; });

$("refs-file").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  if (!file) return;
  const status = $("refs-status");
  if (file.size > 10 * 1024 * 1024) { status.textContent = "That file is over 10 MB."; return; }
  status.textContent = `Reading ${file.name}...`;
  try {
    const r = await postJSON("/v1/extract", file);
    $("refs-text").value = r.text;
    status.textContent = `Found ${r.references} references in ${file.name}. Review them, then press Check references.`
      + (r.references > 100 ? " Only the first 100 are checked." : "");
  } catch (e) {
    status.textContent = `Could not read ${file.name}: ${e.message}`;
  } finally {
    ev.target.value = "";  // choosing the same file again fires change
  }
});

$("refs-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const text = $("refs-text").value.trim();
  const out = $("refs-out");
  if (text.length < 10) { $("refs-status").textContent = "Paste at least one reference."; return; }
  $("refs-go").disabled = true;
  $("refs-status").textContent = "Checking... (a long list can take a minute)";
  out.replaceChildren();
  $("refs-summary").hidden = true;
  try {
    const results = await postJSON("/v1/check", { text });
    summary(results);
    results.forEach((r, i) => out.append(referenceCard(r, i)));
    $("refs-status").textContent = `Done: ${results.length} references checked.`;
  } catch (e) {
    $("refs-status").textContent = "Could not check the list.";
    out.replaceChildren(el("p", { class: "error" }, `Could not check: ${e.message}`));
  } finally {
    $("refs-go").disabled = false;
  }
});

// ---------------------------------------------------------------- claims

function claimCard(r) {
  if (r.status !== "ok") {
    return el("article", { class: "card" }, el("span", { class: "pill v-needs_review" }, "No source text"),
      el("p", {}, r.explanation || "The cited paper's text could not be read."),
      r.citation ? el("p", { class: "status" }, `Citation check: ${r.citation.verdict}. ${r.citation.explanation}`) : null);
  }
  const ev = el("ol", { class: "evidence" });
  (r.evidence || []).forEach((s, i) => {
    const sec = r.evidence_sections ? el("span", { class: "section" }, r.evidence_sections[i]) : null;
    ev.append(el("li", {}, sec, s));
  });
  const probs = el("tbody");
  for (const [k, v] of Object.entries(r.probabilities || {})) {
    probs.append(el("tr", {}, el("td", {}, k), el("td", {}, `${Math.round(v * 100)}%`)));
  }
  const ft = r.full_text
    ? el("p", { class: "status" }, "Full text: ", link(r.full_text.pmcid, r.full_text.url),
      `, licence ${r.full_text.licence || "not open (text withheld)"}`)
    : null;
  let reviewer = null;
  if (r.reviewer && r.reviewer.status === "ok") {
    reviewer = el("p", {}, el("strong", {}, "LLM second opinion: "),
      `${r.reviewer.label}${r.reviewer.trusted ? "" : " (not trusted: failed a guardrail)"}`);
  } else if (r.reviewer) {
    reviewer = el("p", { class: "status" }, `LLM second opinion unavailable (${r.reviewer.status}).`);
  }
  return el("article", { class: "card" },
    el("div", {}, el("span", { class: `pill l-${r.label}` }, r.label), " ",
      el("span", { class: "status" }, `confidence ${Math.round(r.confidence * 100)}%, ${r.scope}`),
      r.needs_review ? el("span", { class: "pill v-needs_review", style: "margin-left:8px" }, "Needs review") : null),
    r.citation ? el("p", { class: "status" }, `Citation check: ${r.citation.verdict}.`) : null,
    ft,
    el("p", {}, el("strong", {}, "Sentences the verifier read:")),
    ev,
    el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Label"), el("th", {}, "Probability"))), probs),
    reviewer);
}

$("claim-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const claim = $("claim-text").value.trim();
  const cited = $("claim-ref").value.trim();
  const out = $("claim-out");
  if (!claim || !cited) { $("claim-status").textContent = "Give the sentence and the cited paper."; return; }
  const body = { claim, source: $("claim-source").value };
  if (/^(PMID:?\s*)?\d{1,9}$/i.test(cited)) body.pmid = cited.replace(/\D/g, "");
  else body.reference = cited;
  $("claim-go").disabled = true;
  $("claim-status").textContent = "Checking...";
  out.replaceChildren();
  try {
    out.append(claimCard(await postJSON("/v1/claim", body)));
    $("claim-status").textContent = "Done: the result is below.";
  } catch (e) {
    $("claim-status").textContent = "Could not check the claim.";
    out.replaceChildren(el("p", { class: "error" }, `Could not check: ${e.message}`));
  } finally {
    $("claim-go").disabled = false;
  }
});

// ---------------------------------------------------------------- status

(async () => {
  const line = $("service-status");
  try {
    const s = await (await fetch("/v1/status")).json();
    const parts = [`Version ${s.version}`];
    parts.push(s.retraction_index ? `retraction index built ${s.retraction_index.built_at.slice(0, 10)}` : "no offline retraction index");
    parts.push(s.claim_verifier ? "claim verifier loaded on demand" : "claim verifier not installed on this server");
    parts.push(s.llm_review ? "LLM second opinion on" : "LLM second opinion off");
    line.textContent = `Online, version ${s.version}`;
    line.parentElement.title = parts.join(", ") + ".";
    if (!s.claim_verifier) $("tab-claim").title = "The claim verifier is not installed on this server.";
  } catch {
    line.textContent = "Service status unavailable";
    line.parentElement.classList.add("down");
  }
})();

// ---------------------------------------------------------------- scroll reveal and counters

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function countUp(node) {
  const target = parseFloat(node.dataset.count);
  const decimals = (node.dataset.count.split(".")[1] || "").length;
  if (reduceMotion) return;
  const start = performance.now();
  const step = (now) => {
    const t = Math.min((now - start) / 1200, 1);
    node.textContent = (target * (1 - Math.pow(1 - t, 3))).toFixed(decimals);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const revealed = document.querySelectorAll(".reveal");
if ("IntersectionObserver" in window) {
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      e.target.classList.add("in");
      e.target.querySelectorAll("[data-count]").forEach(countUp);
      io.unobserve(e.target);
    }
  }, { threshold: 0.15, rootMargin: "0px 0px -40px 0px" });
  revealed.forEach((n) => io.observe(n));
} else {
  revealed.forEach((n) => n.classList.add("in"));
}
