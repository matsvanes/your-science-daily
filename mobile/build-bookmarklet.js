// Turns each *-bookmarklet.js source in this directory into a single-line
// `javascript:` URI you can paste into a bookmark's URL field.
//
// First copy the *.example.js template(s) you want to a real filename
// without ".example" (e.g. capture-bookmarklet.example.js ->
// capture-bookmarklet.js) and fill in your DASHBOARD_URL/PASSWORD there -
// those real filenames are gitignored specifically so your password never
// gets committed. This script only picks up the real (non-.example) files,
// so the templates alone are never enough to build from.
//
// Run: node mobile/build-bookmarklet.js
const fs = require("fs");
const path = require("path");

const files = fs
  .readdirSync(__dirname)
  .filter((name) => name.endsWith("-bookmarklet.js") && name !== path.basename(__filename))
  .sort();

for (const file of files) {
  const source = fs.readFileSync(path.join(__dirname, file), "utf8");

  // Only whole-line comments are stripped - never rely on inline trailing
  // comments in these source files (e.g. "var x = 1; // note"), since
  // collapsing newlines afterward would silently swallow everything past
  // the first one into that same comment. Keep comments on their own line.
  const withoutComments = source
    .split("\n")
    .filter((line) => !line.trim().startsWith("//"))
    .join("\n");

  const minified = withoutComments.replace(/\s+/g, " ").trim();
  const bookmarklet = "javascript:" + encodeURIComponent(minified);

  console.log(`--- ${file} (${bookmarklet.length} chars) ---`);
  console.log(bookmarklet);
  console.log();
}
