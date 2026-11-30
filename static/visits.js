window.addEventListener("pageshow", () => {
  let source = "direct";
  if (document.referrer) {
    source = new URL(document.referrer).origin === location.origin ? "internal" : "external";
  }
  fetch("/blog-visit", {
    method: "POST", credentials: "omit", referrerPolicy: "no-referrer", keepalive: true,
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({path: location.pathname, source}),
  }).catch(() => {});
});
