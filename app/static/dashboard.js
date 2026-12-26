const $ = (id) => document.getElementById(id);
const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});
const money = (cents) => usd.format(cents / 100);
let events = [],
  names = {},
  last = JSON.parse(sessionStorage.getItem("last") || "null"),
  refreshing = false;
$("retry").hidden = !last;
function render() {
  const filter = $("filter").value.toLowerCase();
  const rows = events
    .filter((e) => !filter || e.outcome === filter)
    .map((e) => {
      const row = document.createElement("tr");
      const time = new Date(e.recorded_at).toLocaleTimeString("en-GB");
      row.innerHTML = `<td><button class="link">${time}</button></td><td>${names[e.source] || e.source} → ${names[e.destination] || e.destination}</td><td>${money(e.cents)}</td><td><span class="badge ${e.outcome}">${e.outcome}</span></td>`;
      row.onclick = () => inspect(e);
      return row;
    });
  $("events").replaceChildren(...rows);
  $("empty").hidden = !!rows.length;
  $("empty").textContent = events.length
    ? "No matching events."
    : "No events yet. Send a payment to begin.";
}
async function inspect(e) {
  const modal = document.querySelector("dialog");
  $("details").textContent = "Loading…";
  modal.showModal();
  try {
    const response = await fetch("/api/transfers/" + e.transfer_id);
    if (!response.ok) throw Error();
    const t = await response.json();
    $("details").textContent = [
      "Request #" + e.seq + "  ·  Worker " + e.worker + "  ·  " + e.outcome,
      "Key   " + t.request_key,
      "Transfer   " + t.id,
      "Requested   " +
        e.source +
        " → " +
        e.destination +
        "   " +
        money(e.cents),
      "Original   " + t.status + "   " + money(t.cents),
      t.reason || "",
      ...t.entries.map(
        (x) =>
          names[x.account] +
          "   " +
          money(x.delta) +
          "   →   " +
          money(x.balance_after),
      ),
    ].join("\n");
  } catch {
    $("details").textContent = "Unable to retrieve ledger entries.";
  }
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const res = await fetch("/api/dashboard");
    if (!res.ok) throw Error();
    const data = await res.json();
    const ac = data.accounts;
    names = Object.fromEntries(ac.map((a) => [a.id, a.name]));
    if (!$("source").options.length) {
      for (const a of ac)
        for (const id of ["source", "destination"])
          $(id).add(new Option(a.name + " · " + a.id, a.id));
      $("destination").selectedIndex = 1;
    }
    $("accounts").innerHTML = ac
      .map(
        (a) =>
          `<article><div>${a.name}<small>•• ${a.id}</small></div><b>${money(a.balance)}</b></article>`,
      )
      .join("");
    const ok =
      ac.every((a) => a.reconciled) &&
      ac.reduce((s, a) => s + a.balance, 0) === 2500000;
    $("health").textContent = ok ? "✓  Ledger reconciled" : "Ledger mismatch";
    $("health").className = ok ? "settled" : "declined";
    for (const id of ["settled", "replays", "declined"])
      $(id).textContent = data[id];
    $("requests").textContent = data.requests_this_minute ?? "Offline";
    events = data.events;
    render();
  } catch {
    $("health").textContent = "Disconnected";
    $("health").className = "declined";
  } finally {
    refreshing = false;
  }
}
async function send(request, count) {
  const buttons = document.querySelectorAll(".composer button");
  buttons.forEach((b) => (b.disabled = true));
  last = request;
  sessionStorage.setItem("last", JSON.stringify(last));
  $("retry").hidden = false;
  $("retry").textContent =
    "Retry " +
    money(request.body.cents) +
    " · " +
    request.body.source +
    " → " +
    request.body.destination;
  $("message").textContent = "Processing…";
  const results = await Promise.allSettled(
    Array.from({ length: count }, async () => {
      const res = await fetch("/api/transfers", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": request.key,
        },
        body: JSON.stringify(request.body),
        signal: AbortSignal.timeout(15000),
      });
      const data = await res.json();
      if (!data.outcome) throw Error();
      return data;
    }),
  );
  const payments = results
    .filter((r) => r.status === "fulfilled")
    .map((r) => r.value);
  const settled = payments.filter((p) => p.outcome === "settled").length;
  const replay = payments.filter((p) => p.outcome === "replay").length;
  $("message").textContent =
    payments.length !== count
      ? "Response missing. Retry with the same key below."
      : payments[0].reason ||
        `${settled} settled · ${replay} replayed · ${money(request.body.cents * settled)} moved`;
  await refresh();
  buttons.forEach((b) => (b.disabled = false));
}
$("form").onsubmit = (e) => {
  e.preventDefault();
  const [whole, fraction = ""] = $("amount").value.split(".");
  const body = {
    source: $("source").value,
    destination: $("destination").value,
    cents: Number(whole) * 100 + Number(fraction.padEnd(2, "0")),
  };
  if (
    body.source === body.destination ||
    body.cents < 1 ||
    body.cents > 100000000
  ) {
    $("message").textContent =
      "Choose different accounts and enter $0.01 to $1,000,000.";
    return;
  }
  send(
    { key: crypto.randomUUID(), body },
    e.submitter?.value === "race" ? 10 : 1,
  );
};
$("filter").onchange = render;
$("retry").onclick = () => send(last, 1);
$("close").onclick = () => document.querySelector("dialog").close();
refresh();
setInterval(refresh, 4000);
