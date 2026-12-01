// Your Science Daily "Capture full text" bookmarklet - readable source.
//
// Copy this file to capture-bookmarklet.js (gitignored - never commit your
// real values), fill in your two values below, then generate the minified
// javascript: URI with: node mobile/build-bookmarklet.js
//
// Why this exists: the Firefox extension can't be sideloaded on Firefox for
// Android the way it can on desktop (no "Load Temporary Add-on"), so this is
// a zero-install equivalent for the one thing that genuinely needs to run
// inside the live, logged-in page - grabbing the article text your SSO
// session is rendering. Adding a paper to the reading list at all doesn't
// need this: just use the dashboard's own "paste a URL" quick-add form
// directly, from any mobile browser, no bookmarklet needed.
//
// Auth uses a `?auth=` query param rather than an Authorization header -
// a plain form-urlencoded POST with no custom headers avoids a CORS
// preflight round trip, which matters more on mobile than on a laptop.

(function () {
  // Fill in these two values before building.
  var DASHBOARD_URL = "https://YOUR-SERVICE.onrender.com";
  var PASSWORD = "YOUR_DASHBOARD_PASSWORD";

  // pubmed.ncbi.nlm.nih.gov is abstract-only by design - the real full text
  // lives on the publisher's site (or PMC, a different ncbi.nlm.nih.gov
  // subdomain that DOES have full text, so it's deliberately excluded here).
  // Capturing straight from a PubMed page just grabs their abstract + page
  // chrome, no better than what's already stored - so instead, follow
  // PubMed's own DOI link to the real article and stop, rather than
  // reporting a false "full text captured".
  if (/(^|\.)pubmed\.ncbi\.nlm\.nih\.gov$/.test(location.hostname)) {
    var doiLink = document.querySelector("a[href*='doi.org']");
    if (doiLink && doiLink.href) {
      alert("Your Science Daily: this is just the PubMed abstract page - taking you to the full text now. Tap Capture again once you're there (log in via SSO first if it's paywalled).");
      location.href = doiLink.href;
      return;
    }
    alert("Your Science Daily: this is just the PubMed abstract page, and no DOI/full-text link was found on it. Find the publisher's page yourself and capture from there instead.");
    return;
  }

  var CANDIDATE_SELECTORS = [
    "article",
    "main",
    "[role='main']",
    ".article-body",
    ".fulltext-view",
    "#content",
  ];
  var MAX_CHARS = 100000;

  function pickSource() {
    var best = null;
    var bestLen = 0;
    for (var i = 0; i < CANDIDATE_SELECTORS.length; i++) {
      var elements = document.querySelectorAll(CANDIDATE_SELECTORS[i]);
      for (var j = 0; j < elements.length; j++) {
        var len = (elements[j].innerText || "").length;
        if (len > bestLen) {
          best = elements[j];
          bestLen = len;
        }
      }
    }
    return best || document.body;
  }

  var text = (pickSource().innerText || "").replace(/\s+/g, " ").trim().slice(0, MAX_CHARS);
  if (!text || text.length < 200) {
    alert("Your Science Daily: couldn't find enough article text on this page. Make sure you're on the full article and logged in.");
    return;
  }

  var endpoint = DASHBOARD_URL.replace(/\/$/, "") + "/curation/capture-full-text?auth=" + encodeURIComponent(PASSWORD);
  var body = "url=" + encodeURIComponent(location.href) + "&full_text=" + encodeURIComponent(text);

  fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
    body: body,
  })
    .then(function (response) {
      return response.json();
    })
    .then(function (data) {
      if (data.ok) {
        alert('Your Science Daily: full text captured for "' + data.title + '".');
      } else {
        alert("Your Science Daily: " + (data.error || "capture failed - is this paper already in your reading list?"));
      }
    })
    .catch(function (error) {
      alert("Your Science Daily: request failed - " + error.message);
    });
})();
