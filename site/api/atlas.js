"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const api = "/challenge/api/work/atlas";
const params = new URLSearchParams(location.search);
const aging = params.get("collection") === "aging";
const collection = aging ? "aging" : "local";
const link = (opts) => "?" + new URLSearchParams({ collection, ...opts });
const state = { rows: [], filtered: [], id: params.get("id"), version: 0 };
const pretty = (k) => k.replaceAll("_", " ");
const title = (k) => pretty(k).replace(/^./, (c) => c.toUpperCase());
const tag = (key, v) =>
  '<a class="tag" href="' + esc(link({ [key]: v })) + '">' + esc(v) + "</a>";
const metric = (name, value) =>
  "<div><small>" + name + "</small><b>" + esc(value ?? "—") + "</b></div>";
const download = (fmt, id) =>
  '<a href="' +
  api +
  esc(link({ format: fmt, full: 1, ...(id ? { id } : {}) })) +
  '">' +
  fmt.toUpperCase() +
  "</a>";
const ref = (id) => '<a href="' + esc(link({ id })) + '">' + esc(id) + "</a>";
const list = (arr, fn) => arr.map(fn).join("");
const value = (v) =>
  Array.isArray(v)
    ? "<ul>" + list(v, (x) => "<li>" + value(x) + "</li>") + "</ul>"
    : v && typeof v === "object"
      ? list(
          Object.entries(v),
          ([k, x]) =>
            "<div><b>" + esc(title(k)) + "</b> " + value(x) + "</div>",
        )
      : esc(v);
const section = (k, v) =>
  v && (!Array.isArray(v) || v.length)
    ? "<section><h3>" +
      esc(title(k)) +
      "</h3><div>" +
      value(v) +
      "</div></section>"
    : "";
function plate(r) {
  const labels = [...r.genes, ...r.mechanisms].slice(0, 8);
  if (!labels.length) return "";
  const height = Math.max(100, labels.length * 32);
  const center = height / 2;
  return (
    '<figure class="plate"><figcaption class="meta">Dossier links · genes and mechanisms</figcaption><svg viewBox="0 0 390 ' +
    height +
    '" role="img" aria-label="Links from this proposal to its indexed terms">' +
    list(labels, (g, i) => {
      const y = i * 32 + 16;
      return (
        '<path d="M 112 ' +
        center +
        " C 164 " +
        center +
        " 148 " +
        y +
        " 198 " +
        y +
        '"/><circle cx="198" cy="' +
        y +
        '" r="4" class="hub"/><text x="211" y="' +
        (y + 5) +
        '">' +
        esc(g.length > 21 ? g.slice(0, 20) + "…" : g) +
        "</text>"
      );
    }) +
    '<circle class="hub" cx="72" cy="' +
    center +
    '" r="40"/><circle cx="72" cy="' +
    center +
    '" r="46"/><text x="72" y="' +
    (center + 5) +
    '" text-anchor="middle">' +
    esc(r.id) +
    "</text></svg><small>Associations supplied by the author. Lines do not imply causation.</small></figure>"
  );
}
function dossier(r) {
  const b = r.body;
  const names = {
    statement: "Proposed explanation",
    hypothesis: "Proposed explanation",
    bull_case: "Supporting argument",
    bear_case: "Counterargument",
    falsify_criteria: "Falsification criteria",
    prior_art: "Prior work",
    value_if_true: "Why it matters",
  };
  const blocks = [
    "statement",
    "hypothesis",
    "mechanism",
    "hidden_assumption",
    "why_it_matters",
    "value_if_true",
    "bull_case",
    "bear_case",
    "competing_explanation",
    "why_better",
    "prior_work",
    "prior_art",
    "predictions",
    "falsify_criteria",
    "cheapest_test",
    "required_data",
    "what_remains_untested",
    "what_would_change",
    "next_decision",
    "what_changed",
    "literature_status",
  ];
  const flags = r.checks.filter((x) => x.status !== "indexed");
  return (
    '<div class="meta">' +
    esc(r.id + "  /  " + r.program + "  /  " + pretty(r.status)) +
    "</div><h2>" +
    esc(r.title) +
    "</h2>" +
    (b.question ? '<p class="lead">' + esc(b.question) + "</p>" : "") +
    list(r.genes, (g) => tag("gene", g)) +
    list(r.mechanisms, (m) => tag("mechanism", m)) +
    '<div class="metrics">' +
    metric("References", r.evidence) +
    metric("For inspection", flags.length) +
    (aging
      ? metric("External audit", b.upstream?.audit)
      : metric("Promise", r.promise) +
        metric("Confidence", r.confidence) +
        metric("Priority", r.priority)) +
    "</div>" +
    '<p class="by"><a href="' +
    esc(r.url) +
    '">' +
    (aging ? "Open Conjectures ↗" : "Original submission") +
    "</a> · " +
    download("md", r.id) +
    " · " +
    download("json", r.id) +
    (r.node
      ? ' · <a href="/science/' + esc(r.node) + '">' + esc(r.node) + "</a>"
      : "") +
    "</p>" +
    (r.parent ? "Earlier version " + ref(r.parent) : "") +
    (r.successors?.length
      ? " · Later versions " + r.successors.map(ref).join(", ")
      : "") +
    (r.focus ? section("Steward rationale", r.focus.note) : "") +
    plate(r) +
    list(blocks, (k) =>
      k === "statement" && b[k] === r.title
        ? ""
        : '<div class="' +
          (k === "bear_case"
            ? "case against"
            : k === "bull_case"
              ? "case"
              : "") +
          '">' +
          section(names[k] || k, b[k]) +
          "</div>",
    ) +
    '<h3>Reference checks</h3><p class="by">Europe PMC metadata can confirm an identifier. Claim support requires reading the source.</p>' +
    list(
      r.checks,
      (x) =>
        '<p><small class="' +
        (x.status === "indexed" ? "" : "flag") +
        '">' +
        esc(x.status + " · " + (x.checked || "pending")) +
        '</small><br><a href="' +
        esc(x.url) +
        '">' +
        esc(x.title || x.url) +
        "</a></p>",
    ) +
    (aging
      ? section(
          "Published audit · before local assessment",
          b.upstream || "No matching trace",
        )
      : "") +
    section(
      "Assessments and review decisions",
      r.reviews.length ? r.reviews : "No reviews yet.",
    ) +
    section("Status history", r.history) +
    (r.audit?.length
      ? "<details><summary>Audit and allocation history</summary>" +
        value(r.audit) +
        "</details>"
      : "") +
    (r.ratings?.comparisons ? section("Pairwise ratings", r.ratings) : "") +
    (r.digest
      ? "<small>Submission SHA-256 · " + esc(r.digest) + "</small>"
      : "<small>Open Conjectures · CC0 · " +
        esc(r.source_doi) +
        " · " +
        esc(r.edition) +
        "</small>")
  );
}
async function request(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "Request failed");
  return result;
}
function showError(e) {
  $("detail").textContent = e.message;
}
async function select(id, scroll = false) {
  const version = ++state.version;
  state.id = id;
  for (const el of $("list").children)
    el.setAttribute("aria-current", String(el.dataset.id === id));
  if (!id) {
    $("detail").textContent = state.rows.length
      ? "No matching records. Reset the filters to see all dossiers."
      : "No local proposals yet. Explore the aging benchmark or claim a hypothesis task.";
    return;
  }
  const opts = { id };
  for (const key of ["gene", "mechanism", "status", "search", "sort"])
    if ($(key).value) opts[key] = $(key).value;
  history.replaceState(null, "", link(opts));
  try {
    const result = await request(api + link({ id }));
    if (version !== state.version) return;
    $("detail").innerHTML = dossier(result.records[0]);
    $("detail").scrollTop = 0;
    if (scroll && matchMedia("(max-width:800px)").matches)
      $("detail").scrollIntoView();
  } catch (e) {
    if (version === state.version) showError(e);
  }
}
function plot(rows) {
  const ranked = rows.filter((r) => r.testability != null);
  $("plot").innerHTML = ranked.length
    ? '<svg viewBox="-10 -10 320 220" aria-label="Impact and testability"><path d="M150 0v200M0 100h300" stroke="currentColor" opacity=".2"/>' +
      list(
        ranked,
        (r) =>
          '<circle role="button" tabindex="0" data-id="' +
          esc(r.id) +
          '" class="' +
          (r.confidence === 3 ? "good" : r.confidence === 1 ? "bad" : "") +
          '" cx="' +
          3 * r.testability +
          '" cy="' +
          (200 - 2 * r.ratings.impact) +
          '" r="' +
          Math.min(10, 3 + Math.sqrt(r.evidence)) +
          '"><title>' +
          esc(r.title) +
          "</title></circle>",
      ) +
      "</svg>"
    : "<p>Waiting for completed comparison ballots.</p>";
}
function filter() {
  const q = $("search").value.trim().toLowerCase(),
    sort = $("sort").value;
  const region = $("region").value;
  const rows = state.rows.filter(
    (r) =>
      (!region ||
        (r.ratings?.comparisons &&
          region ===
            String(+(r.ratings.impact >= 50)) +
              String(+(r.testability >= 50)))) &&
      ["gene", "mechanism"].every(
        (k) => !$(k).value || r[k + "s"].includes($(k).value),
      ) &&
      (!$("status").value || r.status === $("status").value) &&
      [r.id, r.title, r.program, ...r.genes, ...r.mechanisms]
        .join(" ")
        .toLowerCase()
        .includes(q),
  );
  const score = (r) => r[sort] ?? r.ratings?.[sort] ?? -1;
  if (sort !== "recent") rows.sort((a, b) => score(b) - score(a));
  state.filtered = rows;
  $("count").textContent = rows.length + " dossiers";
  $("apply").textContent = "Apply to " + rows.length;
  $("apply").disabled = !rows.length || rows.length > 100;
  $("list").innerHTML = list(
    rows,
    (r) =>
      '<button data-id="' +
      esc(r.id) +
      '"><span class="meta">' +
      esc(r.id + " · " + pretty(r.status)) +
      "</span><b>" +
      esc(r.title) +
      "</b><small>" +
      esc(r.genes.slice(0, 3).join(" · ") || r.program) +
      "  /  " +
      r.evidence +
      " refs" +
      (r.flagged ? " · " + r.flagged + " flagged" : "") +
      (sort !== "recent" && score(r) >= 0
        ? " · " + esc(sort) + " " + score(r)
        : "") +
      "</small></button>",
  );
  plot(rows);
  select(rows.some((r) => r.id === state.id) ? state.id : rows[0]?.id);
}
async function init() {
  for (const k of ["local", "aging"]) {
    $(k).setAttribute("aria-pressed", String(k === collection));
    $(k).onclick = () => location.assign("?collection=" + k);
  }
  $("notice").textContent = aging
    ? "32 external, untested proposals from Open Conjectures · CC0. Excluded from the research graph and ranking."
    : "Follow a proposal from its first review through testing, replication and retirement.";
  $("steer").hidden = $("mapToggle").hidden = aging;
  $("downloads").innerHTML = ["json", "jsonl", "csv", "md"]
    .map((f) => download(f))
    .join("");
  $("mapToggle").onclick = () => {
    $("landscape").hidden = !$("landscape").hidden;
  };
  $("region").onchange = filter;
  $("reset").onclick = () => location.assign(link({}));
  state.rows = (await request(api + link({}))).records;
  if (aging)
    $("notice").textContent +=
      " " +
      state.rows.filter((r) => r.assessment_count).length +
      " assessed locally · " +
      state.rows.reduce((total, r) => total + r.flagged, 0) +
      " reference flags.";
  for (const k of ["gene", "mechanism", "status"]) {
    const values = new Set(
      state.rows.flatMap((r) => (k === "status" ? r.status : r[k + "s"])),
    );
    $(k).add(new Option("All " + (k === "status" ? "stages" : k + "s"), ""));
    for (const v of [...values].sort()) $(k).add(new Option(pretty(v), v));
    $(k).hidden = !values.size || (aging && k === "status");
  }
  if (aging) {
    for (const option of $("sort").options)
      option.hidden = !["recent", "evidence"].includes(option.value);
    $("sort").options[0].text = "Source order";
  }
  for (const key of ["gene", "mechanism", "status", "search", "sort"]) {
    if (params.has(key)) $(key).value = params.get(key);
    $(key).oninput = filter;
  }
  $("list").onclick = $("plot").onclick = (e) => {
    const el = e.target.closest("[data-id]");
    if (el) select(el.dataset.id, true);
  };
  $("plot").onkeydown = (e) => {
    if (["Enter", " "].includes(e.key) && e.target.dataset.id)
      select(e.target.dataset.id, true);
  };
  $("focus").onsubmit = async (e) => {
    e.preventDefault();
    const ids = state.filtered.map((r) => r.id);
    const key = $("key").value;
    $("key").value = "";
    try {
      const response = await request(api + "/focus", {
        method: "POST",
        headers: {
          Authorization: "Bearer " + key,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ids,
          weight: Number($("weight").value),
          note: $("reason").value,
        }),
      });
      $("message").textContent = "Updated " + response.updated + " records.";
      state.rows = (await request(api + link({}))).records;
      filter();
    } catch (err) {
      $("message").textContent = err.message;
    }
  };
  filter();
}
init().catch(showError);
