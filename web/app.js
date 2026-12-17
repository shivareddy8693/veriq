const $ = (id) => document.getElementById(id);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const money = (n) =>
  n == null
    ? "—"
    : "$" +
      Number(n).toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      });
let cases = [],
  current,
  worker;
const status = (c) =>
  '<span class="badge ' + c.status + '">' + esc(c.status) + "</span>";
function render() {
  const flagged = cases.filter((c) => c.severity !== "clean").length;
  $("metrics").innerHTML = [
    ["Transactions", cases.length],
    ["Flagged", flagged],
    ["Clean", cases.length - flagged],
    ["Open reviews", cases.filter((c) => c.status === "open").length],
  ]
    .map(
      ([label, value]) =>
        "<div><span>" + label + "</span><b>" + value + "</b></div>",
    )
    .join("");
  const filtered = cases.filter(
    (c) =>
      (!$("filter").value || c.status === $("filter").value.toLowerCase()) &&
      [
        c.transaction_id,
        c.transaction.merchant,
        ...c.exception_codes.map((x) => x.replaceAll("_", " ")),
      ]
        .join(" ")
        .toLowerCase()
        .includes($("query").value.toLowerCase()),
  );
  if (!filtered.includes(current)) current = filtered[0];
  $("count").textContent = filtered.length + " records";
  $("queue").innerHTML =
    filtered
      .map(
        (c, i) =>
          `<button class="item ${current === c ? "active" : ""}" data-id="${i}"><div><b>${esc(c.transaction.merchant)}</b><span>${esc(c.transaction_id)} · Row ${c.transaction.source_row}</span></div><b>${money(c.transaction.amount)}</b>${status(c)}</button>`,
      )
      .join("") || "<p>No matching records</p>";
  $("queue")
    .querySelectorAll("button")
    .forEach(
      (el, i) =>
        (el.onclick = () => {
          current = filtered[i];
          render();
          if (innerWidth < 850)
            $("detail").scrollIntoView({ behavior: "smooth" });
        }),
    );
  const c = current;
  if (!c) {
    $("detail").innerHTML = "<p>Change your filters to select a record.</p>";
    return;
  }
  const t = c.transaction;
  $("detail").innerHTML =
    `<div class="flex"><div class="eyebrow">${esc(t.transaction_id)} &nbsp; / &nbsp; ROW ${t.source_row}</div>${status(c)}</div>
 <h2>${esc(t.merchant)}</h2><div class="sub">${t.date} &nbsp; · &nbsp; ${c.severity === "clean" ? "Checks passed" : c.severity + " severity"}</div>
 <div class="amounts">${["charge", "invoice", "receipt"].map((k) => `<div><span>${k}</span><b>${money(k === "charge" ? t.amount : c.documents[k]?.amount)}</b>${c.differences_usd[k] ? "<em>" + money(c.differences_usd[k]) + " off</em>" : ""}</div>`).join("")}</div>
 <h3>Findings <small>Rule template</small></h3><p>${esc(c.explanation.summary)}</p>
 ${c.model_note ? '<details class="model"><summary>View saved Qwen explanation</summary><p>' + esc(c.model_note.summary) + "</p><small>Precomputed on this sample · verify against the evidence</small></details>" : ""}
 <h3>Policy evidence</h3>
 ${c.policy.map((p) => `<details><summary><span>${p.source_id}</span> ${esc(p.title)} <small>${c.required_ids.includes(p.source_id) ? "p. " + p.page : "context"}</small></summary><p>${esc(p.text)}</p></details>`).join("")}
 <details><summary>Source records and rule codes</summary><pre>${esc(JSON.stringify({ exceptions: c.exception_codes, documents: c.documents, approvals: c.approvals }, null, 2))}</pre></details>
 ${c.severity === "clean" ? "" : `<h3>Reviewer decision</h3><textarea maxlength="1000" placeholder="Add a review note" aria-label="Review note" id="note">${esc(c.reviewer_note)}</textarea><div class="flex"><select id="decision" aria-label="Decision"><option>Reviewed</option><option ${c.status === "resolved" ? "selected" : ""}>Resolved</option></select><button id="save">Save review</button></div>`}`;
  if ($("save"))
    $("save").onclick = () => {
      c.status = $("decision").value.toLowerCase();
      c.reviewer_note = $("note").value;
      c.reviewed_at = new Date().toISOString();
      $("notice").textContent =
        "Review saved for " +
        c.transaction_id +
        " in this tab. Export a report to keep your changes.";
      render();
    };
}
function load(data, custom = false) {
  cases = data;
  current = null;
  $("filter").value = $("query").value = "";
  $("origin").textContent = custom
    ? "SYNTHETIC DATA  /  LOCAL BATCH"
    : "SYNTHETIC DATA  /  SAMPLE BATCH";
  $("notice").textContent = "";
  render();
}
async function sample() {
  try {
    load(await (await fetch("sample.json")).json());
  } catch {
    $("notice").textContent = "Could not load the sample. Please retry.";
  }
}
$("query").oninput = $("filter").onchange = render;
$("reset").onclick = sample;
function csv() {
  const keys = [
    "transaction_id",
    "source_row",
    "merchant",
    "amount",
    "exception_codes",
    "status",
    "severity",
    "reviewer_note",
    "reviewed_at",
  ];
  const quote = (x) => {
    let s = String(x ?? "");
    return (
      '"' + (/^\s*[=+@-]/.test(s) ? "'" : "") + s.replaceAll('"', '""') + '"'
    );
  };
  return [
    keys.join(","),
    ...cases.map((c) => {
      const row = {
        ...c.transaction,
        ...c,
        exception_codes: c.exception_codes.join(" | "),
      };
      return keys.map((k) => quote(row[k])).join(",");
    }),
  ].join("\r\n");
}
for (const ext of ["csv", "json"])
  $(ext).onclick = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(
      new Blob([ext === "csv" ? csv() : JSON.stringify(cases, null, 2)], {
        type: ext === "csv" ? "text/csv" : "application/json",
      }),
    );
    link.download = "vouchertrace." + ext;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };
const dialog = document.querySelector("dialog");
$("upload").onclick = () => dialog.showModal();
$("close").onclick = () => dialog.close();
dialog.onclose = () => {
  worker?.terminate();
  $("run").disabled = false;
  $("progress").textContent = "";
};
$("form").onsubmit = (e) => {
  e.preventDefault();
  const files = Array.from($("files").files);
  if (
    files.length !== 4 ||
    [
      "transactions.csv",
      "approvals.csv",
      "documents.zip",
      "expense_policy.pdf",
    ].some((n) => !files.find((f) => f.name === n)) ||
    files.some((f) => f.size > 8000000)
  ) {
    $("progress").textContent = "Choose the four named files, each under 8 MB.";
    return;
  }
  $("run").disabled = true;
  $("progress").textContent = "Loading Python and checking documents locally…";
  worker = new Worker("worker.js");
  function error(msg) {
    $("progress").textContent = msg;
    $("run").disabled = false;
    worker.terminate();
  }
  worker.onmessage = ({ data }) => {
    if (data.error) return error(data.error);
    load(data.cases, true);
    dialog.close();
  };
  worker.onerror = () =>
    error("Could not start document checks. Reload and try again.");
  worker.postMessage(files);
};
sample();
